/*
 * Wi-Fi uplink over MQTT, for when the box cannot open HTTPS to the ground station.
 * (In the Wokwi simulator the hosting edge refused the TLS handshake from Wokwi's
 * shared internet gateway.) Plain MQTT to a public broker, port 1883:
 *
 *   publish   resqbox/v1/{RQ_ROOM}/up     "<packet hex>"   "hello" (asks the time)   "live" (every 10 s)
 *                                         "hit" (impact felt: your car stops on the map)   "armed"
 *   subscribe resqbox/v1/{RQ_ROOM}/down   "ack <hex>"  "time <unix>"  "rej <reason>"
 *                                         "gps <lat> <lon> <km/h>": your ★ car on the live map, every
 *                                         second while the map is open. The box uses it as its GPS,
 *                                         so it is wherever you put / drive the car on the map.
 *
 * The ground station subscribes to the same broker (resqbox/world/mqtt_bridge.py).
 * Every packet and every confirmation is HMAC-signed, so a public topic is fine: anyone can
 * read or publish, nobody can forge an alert or a confirmation.
 * Network work runs in its own FreeRTOS task, as in radio_wifi.h.
 */
#ifndef RESQBOX_RADIO_MQTT_H
#define RESQBOX_RADIO_MQTT_H

#include <WiFi.h>
#include <PubSubClient.h>
#include <time.h>
#include "radio.h"
#include "config.h"

class RqMqttUplink : public RqRadio {
public:
    RqMqttUplink() : mqtt(net) {}

    const char *name() const override { return "Wi-Fi/MQTT"; }

    bool begin() override {
        self_ = this;
        txq = xQueueCreate(8, sizeof(RqFrame));
        rxq = xQueueCreate(8, sizeof(RqFrame));
        strcpy(stat, "Wi-Fi connecting");
        snprintf(up, sizeof up, "resqbox/v1/%s/up", RQ_ROOM);
        snprintf(down, sizeof down, "resqbox/v1/%s/down", RQ_ROOM);
        xTaskCreatePinnedToCore(task_entry, "rq_mqtt", 8192, this, 1, nullptr, 0);
        return true;
    }

    bool send(const uint8_t *pkt, size_t len) override {
        if (len > RQ_MAX_FRAME) return false;
        RqFrame f; f.len = (uint8_t)len; memcpy(f.data, pkt, len);
        return xQueueSend(txq, &f, 0) == pdTRUE;
    }

    size_t poll(uint8_t *out) override {
        RqFrame f;
        if (xQueueReceive(rxq, &f, 0) != pdTRUE) return 0;
        memcpy(out, f.data, f.len);
        return f.len;
    }

    const char *status() const override { return stat; }

    void note(const char *what) override {
        strncpy(note_buf, what, sizeof note_buf - 1); note_buf[sizeof note_buf - 1] = 0;
        note_fresh = true;
    }

    bool map_gps(double &lat, double &lon, double &kmh) override {
        if (!gps_fresh) return false;
        lat = gps_lat; lon = gps_lon; kmh = gps_kmh; gps_fresh = false;
        return true;
    }

    uint32_t network_time() const override {
        time_t now = time(nullptr);
        if (now > 1700000000) return (uint32_t)now;
        if (srv_time) return srv_time + (millis() - srv_time_ms) / 1000;
        return 0;
    }

private:
    WiFiClient net;
    PubSubClient mqtt;
    QueueHandle_t txq = nullptr, rxq = nullptr;
    char stat[24];
    char up[48], down[48];
    volatile uint32_t srv_time = 0, srv_time_ms = 0;
    volatile double gps_lat = 0, gps_lon = 0, gps_kmh = 0;
    volatile bool gps_fresh = false, note_fresh = false;
    char note_buf[16];
    static RqMqttUplink *self_;
    int connects = 0;

    static void task_entry(void *self) { static_cast<RqMqttUplink *>(self)->run(); }
    void set_status(const char *s) { strncpy(stat, s, sizeof stat - 1); stat[sizeof stat - 1] = 0; }

    static void on_message(char *topic, uint8_t *payload, unsigned int len) {
        (void)topic;
        char msg[160];
        if (len >= sizeof msg) return;
        memcpy(msg, payload, len); msg[len] = 0;
        RqMqttUplink *me = self_;
        if (!strncmp(msg, "time ", 5)) {
            me->srv_time = strtoul(msg + 5, nullptr, 10);
            me->srv_time_ms = millis();
            Serial.printf("[mqtt] ground station reachable, time %lu\n", (unsigned long)me->srv_time);
            me->set_status("MQTT + server ok");
        } else if (!strncmp(msg, "ack ", 4)) {
            RqFrame f; f.len = 0;
            for (const char *p = msg + 4; p[0] && p[1] && f.len < RQ_MAX_FRAME; p += 2) {
                char b[3] = {p[0], p[1], 0};
                f.data[f.len++] = (uint8_t)strtol(b, nullptr, 16);
            }
            Serial.printf("[mqtt] confirmation from the station (%u B)\n", f.len);
            xQueueSend(me->rxq, &f, 0);
        } else if (!strncmp(msg, "gps ", 4)) {
            double la, lo, v;
            if (sscanf(msg + 4, "%lf %lf %lf", &la, &lo, &v) == 3) {
                me->gps_lat = la; me->gps_lon = lo; me->gps_kmh = v; me->gps_fresh = true;
            }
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
        mqtt.setServer(RQ_MQTT_HOST, RQ_MQTT_PORT);
        mqtt.setCallback(on_message);
        mqtt.setBufferSize(512);
        mqtt.setKeepAlive(60);
        mqtt.setSocketTimeout(10);
        // A unique client id per run. Wokwi's random numbers repeat from run to run, and two
        // clients with the same id knock each other off the broker (endless reconnects), so mix
        // in the wall-clock time from NTP (waits up to 5 s for it).
        for (int i = 0; i < 20 && time(nullptr) < 1700000000; i++) vTaskDelay(pdMS_TO_TICKS(250));
        char id[40];
        snprintf(id, sizeof id, "resqbox-%08lX-%08lX-%04X", (unsigned long)RQ_DEVICE_ID,
                 (unsigned long)(time(nullptr) ^ micros()), (unsigned)(esp_random() & 0xFFFF));
        while (!mqtt.connected()) {
            if (WiFi.status() != WL_CONNECTED) connect_wifi();
            if (mqtt.connect(id)) {
                mqtt.subscribe(down);
                Serial.printf("[mqtt] connected to %s, room \"%s\"\n", RQ_MQTT_HOST, RQ_ROOM);
                if (++connects > 1)
                    Serial.printf("[mqtt] reconnect #%d. Many of these? Close any other Wokwi tab running this box\n", connects - 1);
                set_status("MQTT ok, server?");
                mqtt.publish(up, "hello");   // the station answers with the time
            } else {
                Serial.printf("[mqtt] broker connect failed (state %d), retrying\n", mqtt.state());
                vTaskDelay(pdMS_TO_TICKS(3000));
            }
        }
    }

    void upload(const RqFrame &f) {
        static const char *hx = "0123456789abcdef";
        char buf[2 * RQ_MAX_FRAME + 1];
        for (int i = 0; i < f.len; i++) { buf[2 * i] = hx[f.data[i] >> 4]; buf[2 * i + 1] = hx[f.data[i] & 15]; }
        buf[2 * f.len] = 0;
        bool ok = mqtt.publish(up, buf);
        Serial.printf("[mqtt] uplink %u B -> %s\n", f.len, ok ? "published" : "FAILED");
    }

    void run() {
        connect_wifi();
        connect_mqtt();
        uint32_t next_hello = millis() + 15000, next_live = millis() + 10000;
        for (;;) {
            if (!mqtt.connected()) connect_mqtt();
            mqtt.loop();
            if (!srv_time && (int32_t)(millis() - next_hello) >= 0) {   // server asleep? ask again
                mqtt.publish(up, "hello");
                next_hello = millis() + 15000;
            }
            if (srv_time && (int32_t)(millis() - next_live) >= 0) {       // "still on": keeps the map GPS coming
                mqtt.publish(up, "live");
                next_live = millis() + 10000;
            }
            if (note_fresh) {
                char n[16];
                strncpy(n, note_buf, sizeof n); n[sizeof n - 1] = 0;
                note_fresh = false;
                mqtt.publish(up, n);
                Serial.printf("[mqtt] told the map: %s\n", n);
            }
            RqFrame f;
            if (xQueueReceive(txq, &f, pdMS_TO_TICKS(50)) == pdTRUE) upload(f);
        }
    }
};

RqMqttUplink *RqMqttUplink::self_ = nullptr;

#endif
