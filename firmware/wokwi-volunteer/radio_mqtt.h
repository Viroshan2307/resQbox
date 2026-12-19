/*
 * Wi-Fi + MQTT link to the resQbox server (public broker, port 1883), used in the Wokwi simulator
 * (whose shared gateway the hosting edge refuses for HTTPS) and by a real unit on a phone hotspot.
 * One connection, two radios on top of it:
 *
 *   RqMqttUplink  the box's satellite / mobile modem stand-in: packets go to the ground station
 *                 through the simulation's satellite or mobile network
 *   RqAirRadio    a LoRa radio on the SHARED AIR: what it sends goes out at this unit's position
 *                 on the map and is heard by units and cars in LoRa range (range by terrain,
 *                 loss, hop limit), what it hears comes back here
 *
 * Crash box (RQ_NODE_ID 0):  topics resqbox/v1/{RQ_ROOM}/up and /down
 * Volunteer unit:            topics resqbox/v1/{RQ_ROOM}/n/{id}/up and /down
 * Messages are listed in resqbox/world/mqtt_bridge.py. Every packet is HMAC-signed, so a public
 * topic is fine: anyone can read or publish, nobody can forge an alert or a confirmation.
 * Network work runs in its own FreeRTOS task, so the detector loop never waits for the network.
 */
#ifndef RESQBOX_RADIO_MQTT_H
#define RESQBOX_RADIO_MQTT_H

#include <WiFi.h>
#include <PubSubClient.h>
#include <time.h>
#include "radio.h"
#include "config.h"

#define RQ_MSG_LEN 112
#define RQ_NODE_AUTO 0xFFFFFFFFUL   // volunteer unit: make a fresh 5Exxxxxx id once the clock is known

struct RqMsg { char s[RQ_MSG_LEN]; };
struct RqAirFrame { uint8_t hops; RqFrame f; };

static bool rq_hex_to_frame(const char *h, RqFrame &f) {
    f.len = 0;
    for (const char *p = h; p[0] && p[1]; p += 2) {
        if (f.len >= RQ_MAX_FRAME) return false;
        char b[3] = {p[0], p[1], 0};
        f.data[f.len++] = (uint8_t)strtol(b, nullptr, 16);
    }
    return f.len > 0;
}

static void rq_frame_to_hex(const uint8_t *p, size_t n, char *out) {
    static const char *hx = "0123456789abcdef";
    for (size_t i = 0; i < n; i++) { out[2 * i] = hx[p[i] >> 4]; out[2 * i + 1] = hx[p[i] & 15]; }
    out[2 * n] = 0;
}

class RqMqttLink {
public:
    // node 0 = the crash box; RQ_NODE_AUTO or a fixed id = a volunteer unit.
    // hello = first message after connecting ("hello air", "vhello 4.0", ...).
    void start(uint32_t node, const char *hello) {
        self_ = this;
        node_id = node;
        strncpy(hello_msg, hello, sizeof hello_msg - 1);
        txq = xQueueCreate(16, sizeof(RqMsg));
        ackq = xQueueCreate(8, sizeof(RqFrame));
        airq = xQueueCreate(12, sizeof(RqAirFrame));
        set_status("Wi-Fi connecting");
        xTaskCreatePinnedToCore(task_entry, "rq_mqtt", 8192, this, 1, nullptr, 0);
    }

    bool publish(const char *text) {
        if (!txq) return false;
        RqMsg m; strncpy(m.s, text, RQ_MSG_LEN - 1); m.s[RQ_MSG_LEN - 1] = 0;
        return xQueueSend(txq, &m, 0) == pdTRUE;
    }
    bool publish_hex(const char *prefix, const uint8_t *p, size_t n) {
        if (n > RQ_MAX_FRAME) return false;
        char m[RQ_MSG_LEN];
        size_t k = strlen(prefix);
        memcpy(m, prefix, k);
        rq_frame_to_hex(p, n, m + k);
        return publish(m);
    }
    bool pop_ack(RqFrame &f) { return ackq && xQueueReceive(ackq, &f, 0) == pdTRUE; }
    bool pop_air(RqAirFrame &f) { return airq && xQueueReceive(airq, &f, 0) == pdTRUE; }
    // Volunteer unit: Accept / Decline pressed on the live map for a crash (1 = accept, 2 = decline),
    // 3 = the map was reset (forget every crash).
    bool pop_cmd(int &what, uint32_t &dev, uint16_t &msg) {
        if (!cmd) return false;
        what = cmd; dev = cmd_dev; msg = cmd_msg; cmd = 0;
        return true;
    }

    // GPS from the live map (simulator). For a volunteer unit also: has mobile network, LoRa range, hops.
    bool map_gps(double &la, double &lo, double &v) {
        if (!gps_fresh) return false;
        la = gps_lat; lo = gps_lon; v = gps_kmh; gps_fresh = false;
        return true;
    }
    volatile bool map_net = false;
    volatile float map_range_km = 5.0f;
    volatile int map_max_hops = 3;
    volatile bool who = false;            // the server lost us (restart): say hello again

    bool server_ok() const { return srv_time != 0 && mqtt_ok; }
    // Nothing from the server for 15 s although it answered before (Wokwi tab paused, broker hiccup).
    bool map_quiet() const { return srv_time != 0 && (uint32_t)(millis() - last_rx_ms) > 15000; }
    uint32_t node() const { return node_id == RQ_NODE_AUTO ? 0 : node_id; }   // 0 until known
    const char *status() const { return stat; }
    uint32_t network_time() const {
        time_t now = time(nullptr);
        if (now > 1700000000) return (uint32_t)now;
        if (srv_time) return srv_time + (millis() - srv_time_ms) / 1000;
        return 0;
    }

private:
    WiFiClient net;
    PubSubClient mqtt{net};
    QueueHandle_t txq = nullptr, ackq = nullptr, airq = nullptr;
    volatile uint32_t node_id = 0;
    char hello_msg[48] = "hello";
    char stat[24];
    char up[64], down[64];
    volatile uint32_t srv_time = 0, srv_time_ms = 0;
    volatile bool mqtt_ok = false;
    volatile int cmd = 0; volatile uint32_t cmd_dev = 0; volatile uint16_t cmd_msg = 0;
    volatile double gps_lat = 0, gps_lon = 0, gps_kmh = 0;
    volatile bool gps_fresh = false;
    volatile uint32_t last_rx_ms = 0;     // when the server last sent us anything
    int connects = 0;
    bool quiet_said = false;
    uint32_t quiet_at = 0;
    static RqMqttLink *self_;

    static void task_entry(void *self) { static_cast<RqMqttLink *>(self)->run(); }
    void set_status(const char *s) { strncpy(stat, s, sizeof stat - 1); stat[sizeof stat - 1] = 0; }

    static void on_message(char *topic, uint8_t *payload, unsigned int len) {
        (void)topic;
        char msg[200];
        if (len >= sizeof msg) return;
        memcpy(msg, payload, len); msg[len] = 0;
        RqMqttLink *me = self_;
        me->last_rx_ms = millis();
        if (!strncmp(msg, "time ", 5)) {
            bool first = me->srv_time == 0;
            me->srv_time = strtoul(msg + 5, nullptr, 10);
            me->srv_time_ms = millis();
            if (first) Serial.printf("[mqtt] ground station reachable, time %lu\n", (unsigned long)me->srv_time);
            me->set_status("MQTT + server ok");
        } else if (!strncmp(msg, "ack ", 4)) {          // station's confirmation (downlink / upload reply)
            RqFrame f;
            if (rq_hex_to_frame(msg + 4, f)) xQueueSend(me->ackq, &f, 0);
        } else if (!strncmp(msg, "rx ", 3)) {           // heard on the shared air
            RqAirFrame a;
            char *sp = strchr(msg + 3, ' ');
            if (sp && rq_hex_to_frame(sp + 1, a.f)) {
                a.hops = (uint8_t)atoi(msg + 3);
                xQueueSend(me->airq, &a, 0);
            }
        } else if (!strncmp(msg, "gps ", 4)) {
            double la, lo, v, range = 5; int net = 0, hops = 3;
            int n = sscanf(msg + 4, "%lf %lf %lf %d %lf %d", &la, &lo, &v, &net, &range, &hops);
            if (n >= 3) {
                me->gps_lat = la; me->gps_lon = lo; me->gps_kmh = v; me->gps_fresh = true;
                if (n >= 6) { me->map_net = net != 0; me->map_range_km = (float)range; me->map_max_hops = hops; }
            }
        } else if (!strncmp(msg, "accept ", 7) || !strncmp(msg, "decline ", 8)) {   // pressed on the live map
            bool acc = msg[0] == 'a';
            unsigned long d = 0; unsigned m = 0;
            if (sscanf(msg + (acc ? 7 : 8), "%lx %u", &d, &m) == 2) {
                me->cmd_dev = (uint32_t)d; me->cmd_msg = (uint16_t)m; me->cmd = acc ? 1 : 2;
            }
        } else if (!strcmp(msg, "forget")) {          // the live map was reset: forget all crashes
            me->cmd = 3;
        } else if (!strcmp(msg, "who")) {
            me->who = true;
        } else if (!strncmp(msg, "rej ", 4)) {
            Serial.printf("[mqtt] station REJECTED the packet: %s\n", msg + 4);
        }
    }

    void connect_wifi() {
        set_status("Wi-Fi connecting");
        WiFi.mode(WIFI_STA);
        // Retry instead of waiting forever, and say what is happening. After two tries on the fixed
        // channel, scan all channels. In Wokwi a crossed-out Wi-Fi icon above the simulation means
        // Wokwi's own network gateway is down: nothing in this code can fix that, reload Wokwi.
        for (int attempt = 1; WiFi.status() != WL_CONNECTED; attempt++) {
            Serial.printf("[wifi] joining \"%s\" (try %d)\n", RQ_WIFI_SSID, attempt);
            WiFi.disconnect();
            if (attempt <= 2) WiFi.begin(RQ_WIFI_SSID, RQ_WIFI_PASS, RQ_WIFI_CHANNEL);
            else WiFi.begin(RQ_WIFI_SSID, RQ_WIFI_PASS);
            for (int i = 0; i < 60 && WiFi.status() != WL_CONNECTED; i++) vTaskDelay(pdMS_TO_TICKS(250));
            if (WiFi.status() != WL_CONNECTED) {
                Serial.printf("[wifi] not connected after 15 s (status %d). In Wokwi: is the Wi-Fi icon above "
                              "the simulation crossed out? Then reload the Wokwi page and press play again\n",
                              (int)WiFi.status());
                set_status("No Wi-Fi: retrying");
            }
        }
        Serial.printf("[wifi] connected, IP %s\n", WiFi.localIP().toString().c_str());
        configTime(0, 0, "pool.ntp.org", "time.google.com");
    }

    void connect_mqtt() {
        set_status("MQTT connecting");
        mqtt_ok = false;
        mqtt.setServer(RQ_MQTT_HOST, RQ_MQTT_PORT);
        mqtt.setCallback(on_message);
        mqtt.setBufferSize(512);
        mqtt.setKeepAlive(60);
        mqtt.setSocketTimeout(10);
        // A unique client id per run. Wokwi's random numbers repeat from run to run, and two
        // clients with the same id knock each other off the broker (endless reconnects), so mix
        // in the wall-clock time from NTP (waits up to 5 s for it).
        for (int i = 0; i < 20 && time(nullptr) < 1700000000; i++) vTaskDelay(pdMS_TO_TICKS(250));
        char id[48];
        snprintf(id, sizeof id, "resqbox-%08lX-%08lX-%04X", (unsigned long)(node_id ? node_id : RQ_DEVICE_ID),
                 (unsigned long)(time(nullptr) ^ micros()), (unsigned)(esp_random() & 0xFFFF));
        while (!mqtt.connected()) {
            if (WiFi.status() != WL_CONNECTED) connect_wifi();
            if (mqtt.connect(id)) {
                mqtt.subscribe(down);
                Serial.printf("[mqtt] connected to %s, room \"%s\"\n", RQ_MQTT_HOST, RQ_ROOM);
                if (++connects > 1)
                    Serial.printf("[mqtt] reconnect #%d. Many of these? Close any other Wokwi tab running this box\n", connects - 1);
                set_status("MQTT ok, server?");
                mqtt.publish(up, hello_msg);   // the station answers with the time
                mqtt_ok = true;
            } else {
                Serial.printf("[mqtt] broker connect failed (state %d), retrying\n", mqtt.state());
                vTaskDelay(pdMS_TO_TICKS(3000));
            }
        }
    }

    void make_topics() {
        if (node_id == RQ_NODE_AUTO) {
            // Wokwi tabs all have the same MAC and the same "random" numbers: use the real clock
            for (int i = 0; i < 40 && time(nullptr) < 1700000000; i++) vTaskDelay(pdMS_TO_TICKS(250));
            uint32_t h = (uint32_t)time(nullptr) * 2654435761UL ^ micros() ^ esp_random();
            h ^= h >> 13; h *= 0x5bd1e995UL; h ^= h >> 15;
            node_id = 0x5E000000UL | (h & 0xFFFFFFUL);
            Serial.printf("[unit] my id %08lX\n", (unsigned long)node_id);
        }
        if (node_id) {
            snprintf(up, sizeof up, "resqbox/v1/%s/n/%08lX/up", RQ_ROOM, (unsigned long)node_id);
            snprintf(down, sizeof down, "resqbox/v1/%s/n/%08lX/down", RQ_ROOM, (unsigned long)node_id);
        } else {
            snprintf(up, sizeof up, "resqbox/v1/%s/up", RQ_ROOM);
            snprintf(down, sizeof down, "resqbox/v1/%s/down", RQ_ROOM);
        }
    }

    void run() {
        connect_wifi();
        make_topics();
        connect_mqtt();
        uint32_t next_hello = millis() + 15000, next_live = millis() + 10000;
        for (;;) {
            if (!mqtt.connected()) connect_mqtt();
            // PubSubClient reads only ONE message per loop(). Wokwi runs slower than real time, so
            // with map GPS every second a backlog grew and alerts / map Accepts reached the board
            // late. Read everything that is waiting before doing anything else.
            mqtt.loop();
            for (int k = 0; k < 24 && net.available() > 0; k++) mqtt.loop();
            if (map_quiet() && !quiet_said) {
                quiet_said = true;
                Serial.println("[mqtt] MAP LINK LOST: nothing from the server for 15 s, reconnecting");
                set_status("Map link lost");
                quiet_at = millis();
                mqtt.disconnect();          // connect_mqtt() runs next round and says hello again
                continue;
            }
            if (quiet_said && (int32_t)(last_rx_ms - quiet_at) > 0) {   // heard from the server again
                quiet_said = false;
                Serial.println("[mqtt] map link back");
                set_status("MQTT + server ok");
            }
            if ((!srv_time || who || quiet_said) && (int32_t)(millis() - next_hello) >= 0) {   // server asleep / restarted
                who = false;
                mqtt.publish(up, hello_msg);
                next_hello = millis() + 15000;
            }
            if (srv_time && (int32_t)(millis() - next_live) >= 0) {       // "still on": keeps the map GPS coming
                mqtt.publish(up, "live");
                next_live = millis() + 10000;
            }
            RqMsg m;
            if (xQueueReceive(txq, &m, pdMS_TO_TICKS(10)) == pdTRUE) {
                bool ok = mqtt.publish(up, m.s);
                if (strlen(m.s) > 40) Serial.printf("[mqtt] %.*s.. -> %s\n", 12, m.s, ok ? "published" : "FAILED");
                else Serial.printf("[mqtt] %s -> %s\n", m.s, ok ? "published" : "FAILED");
            }
        }
    }
};

RqMqttLink *RqMqttLink::self_ = nullptr;

// The crash box's satellite / mobile modem stand-in. Owns the link (call begin() first).
class RqMqttUplink : public RqRadio {
public:
    explicit RqMqttUplink(RqMqttLink &l, uint32_t node = 0, const char *hello = "hello") : link(l), node_(node) {
        strncpy(hello_, hello, sizeof hello_ - 1);
    }
    const char *name() const override { return "Wi-Fi/MQTT"; }
    bool begin() override { link.start(node_, hello_); return true; }
    bool send(const uint8_t *pkt, size_t len) override { return link.publish_hex("", pkt, len); }
    size_t poll(uint8_t *out) override {
        RqFrame f;
        if (!link.pop_ack(f)) return 0;
        Serial.printf("[mqtt] confirmation from the station (%u B)\n", f.len);
        memcpy(out, f.data, f.len);
        return f.len;
    }
    const char *status() const override { return link.status(); }
    void note(const char *what) override { link.publish(what); }
    bool map_gps(double &lat, double &lon, double &kmh) override { return link.map_gps(lat, lon, kmh); }
    uint32_t network_time() const override { return link.network_time(); }
private:
    RqMqttLink &link;
    uint32_t node_;
    char hello_[24] = "hello";
};

// LoRa on the simulated shared air (Wokwi). Same interface as the real chip (radio_lora.h).
class RqAirRadio : public RqRadio {
public:
    explicit RqAirRadio(RqMqttLink &l) : link(l) {}
    const char *name() const override { return "LoRa (sim air)"; }
    bool begin() override { return true; }       // the link is started by its owner
    bool send(const uint8_t *pkt, size_t len) override { return send_hops(pkt, len, 0); }
    bool send_hops(const uint8_t *pkt, size_t len, uint8_t hops) override {
        char pre[8];
        snprintf(pre, sizeof pre, "tx %u ", (unsigned)hops);
        return link.publish_hex(pre, pkt, len);
    }
    size_t poll(uint8_t *out) override {
        RqAirFrame a;
        if (!link.pop_air(a)) return 0;
        hops_ = a.hops;
        memcpy(out, a.f.data, a.f.len);
        return a.f.len;
    }
    uint8_t last_hops() const override { return hops_; }
    const char *status() const override { return link.server_ok() ? "LoRa air ok" : "LoRa air: no link"; }
private:
    RqMqttLink &link;
    uint8_t hops_ = 0;
};

#endif
