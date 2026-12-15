/*
 * Wi-Fi uplink: posts each signed packet to the ground station over HTTP(S)
 *   POST {RQ_SERVER}/api/device/uplink?room={RQ_ROOM}   {"hex": "..."}
 * and turns the "ack_hex" in the reply (the station-signed confirmation) into
 * a received frame, exactly as if it had come back over the air.
 *
 * The network work runs in its own FreeRTOS task, so a slow server (the free
 * hosted site takes up to a minute to wake up) never stalls crash detection,
 * the buzzer or the buttons.
 */
#ifndef RESQBOX_RADIO_WIFI_H
#define RESQBOX_RADIO_WIFI_H

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
#include "radio.h"
#include "config.h"

class RqWifiUplink : public RqRadio {
public:
    const char *name() const override { return "Wi-Fi"; }

    bool begin() override {
        txq = xQueueCreate(8, sizeof(RqFrame));
        rxq = xQueueCreate(8, sizeof(RqFrame));
        strcpy(stat, "Wi-Fi connecting");
        xTaskCreatePinnedToCore(task_entry, "rq_wifi", 8192, this, 1, nullptr, 0);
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

    uint32_t network_time() const override {
        time_t now = time(nullptr);
        if (now > 1700000000) return (uint32_t)now;                       // NTP
        if (srv_time) return srv_time + (millis() - srv_time_ms) / 1000;   // from the server
        return 0;
    }

private:
    QueueHandle_t txq = nullptr, rxq = nullptr;
    char stat[24];
    volatile uint32_t srv_time = 0, srv_time_ms = 0;

    static void task_entry(void *self) { static_cast<RqWifiUplink *>(self)->run(); }

    void set_status(const char *s) { strncpy(stat, s, sizeof stat - 1); stat[sizeof stat - 1] = 0; }

    void connect() {
        set_status("Wi-Fi connecting");
        WiFi.mode(WIFI_STA);
        WiFi.begin(RQ_WIFI_SSID, RQ_WIFI_PASS, RQ_WIFI_CHANNEL);
        while (WiFi.status() != WL_CONNECTED) vTaskDelay(pdMS_TO_TICKS(250));
        Serial.printf("[wifi] connected, IP %s\n", WiFi.localIP().toString().c_str());
        configTime(0, 0, "pool.ntp.org", "time.google.com");
    }

    // HTTP(S) request. Returns the status code (<0 on a connection error).
    int request(const String &path, const String *body, String &reply) {
        String url = String(RQ_SERVER) + path;
        rq_net_busy = true;
        int code = request_inner(url, body, reply);
        rq_net_busy = false;
        return code;
    }

    int request_inner(const String &url, const String *body, String &reply) {
        HTTPClient http;
        WiFiClientSecure tls;
        WiFiClient plain;
        bool ok;
        if (url.startsWith("https")) {
            tls.setInsecure();   // prototype: packets are already signed end to end (HMAC)
            ok = http.begin(tls, url);
        } else {
            ok = http.begin(plain, url);
        }
        if (!ok) return -1;
        http.setTimeout(30000);
        http.setConnectTimeout(30000);
        if (url.startsWith("https")) tls.setHandshakeTimeout(60);
        int code;
        if (body) {
            http.addHeader("Content-Type", "application/json");
            code = http.POST(*body);
        } else {
            code = http.GET();
        }
        if (code > 0) reply = http.getString();
        else {
            // say why the connection failed: DNS, TCP or TLS
            char tls_err[96] = "";
            if (url.startsWith("https")) tls.lastError(tls_err, sizeof tls_err);
            IPAddress ip;
            String host = url.substring(url.indexOf("//") + 2);
            host = host.substring(0, host.indexOf('/') < 0 ? host.length() : host.indexOf('/'));
            bool dns = WiFi.hostByName(host.c_str(), ip) == 1;
            Serial.printf("[wifi] %s failed: %s | DNS %s -> %s | TLS: %s\n", host.c_str(),
                          HTTPClient::errorToString(code).c_str(), dns ? "ok" : "FAILED",
                          dns ? ip.toString().c_str() : "-", tls_err[0] ? tls_err : "no error");
        }
        http.end();
        return code;
    }

    // Wake the server (the free hosted plan sleeps) and learn the time.
    void warm_up() {
        set_status("server waking up");
        for (int i = 0; i < 30; i++) {          // a cold free server can take a minute or two
            String reply;
            int code = request("/api/device/time", nullptr, reply);
            if (code == 200) {
                srv_time = (uint32_t)reply.toInt();
                srv_time_ms = millis();
                set_status("Wi-Fi + server ok");
                Serial.printf("[wifi] ground station reachable, time %lu\n", (unsigned long)srv_time);
                return;
            }
            Serial.printf("[wifi] server not ready (HTTP %d), retrying; server: %s\n", code, RQ_SERVER);
            set_status(i < 3 ? "server waking up" : "server unreachable");
            vTaskDelay(pdMS_TO_TICKS(3000));
        }
    }

    void upload(const RqFrame &f) {
        static const char *hx = "0123456789abcdef";
        String body = "{\"hex\":\"";
        for (int i = 0; i < f.len; i++) { body += hx[f.data[i] >> 4]; body += hx[f.data[i] & 15]; }
        body += "\"}";
        String reply;
        int code = request(String("/api/device/uplink?room=") + RQ_ROOM, &body, reply);
        Serial.printf("[wifi] uplink %u B -> HTTP %d %s\n", f.len, code, reply.substring(0, 160).c_str());
        if (code != 200) { set_status(code < 0 ? "server unreachable" : "server error"); return; }
        set_status("Wi-Fi + server ok");
        int k = reply.indexOf("\"ack_hex\":\"");
        if (k < 0) return;
        k += 11;
        RqFrame ack; ack.len = 0;
        while (k + 1 < (int)reply.length() && reply[k] != '"' && ack.len < RQ_MAX_FRAME) {
            ack.data[ack.len++] = (uint8_t)strtol(reply.substring(k, k + 2).c_str(), nullptr, 16);
            k += 2;
        }
        xQueueSend(rxq, &ack, 0);
    }

    void run() {
        connect();
        warm_up();
        for (;;) {
            if (WiFi.status() != WL_CONNECTED) connect();
            RqFrame f;
            if (xQueueReceive(txq, &f, pdMS_TO_TICKS(200)) == pdTRUE) upload(f);
        }
    }
};

#endif
