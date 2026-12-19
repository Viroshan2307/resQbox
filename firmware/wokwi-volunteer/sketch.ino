/*
 * resQbox volunteer unit firmware (ESP32). Fitted in an ordinary vehicle (car, bus, lorry).
 *
 * It listens on LoRa for crash alerts from resQbox black boxes nearby, and:
 *   - shows how far and which way the crash is ("CRASH 1.2 km NE"), beeps, red LED
 *   - ACCEPT button: sends a signed "volunteer accepted" packet back over LoRa; the crashed
 *     box shows "Help coming (N volunteers)"
 *   - relays what it hears (alerts, reports, confirmations, accepts) once, with a hop limit,
 *     so an alert travels further than one radio's range
 *   - gateway: when it has mobile network (blue LED) it uploads what it carries to the ground
 *     station, and rebroadcasts the station's signed confirmation over LoRa so the crashed box
 *     learns help is on the way and stops resending
 * Same packet format as the black box and the Python ground station (resqbox_protocol.h).
 *
 * Wokwi: LoRa is the simulated shared air (radio_mqtt.h, RqAirRadio), and GPS + "has mobile
 * network" come from this unit's car on the live map. Real unit: SX1278 Ra-02 (radio_lora.h),
 * NEO-6M GPS, and a phone hotspot for the gateway role.
 */
#include <Arduino.h>
#include <Wire.h>
#include <math.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <mbedtls/md.h>

#include "config.h"
#include "resqbox_protocol.h"
#include "radio.h"
#if RQ_USE_WIFI
#include "radio_mqtt.h"
#endif
#if RQ_USE_LORA
#include "radio_lora.h"
#endif
#if RQ_GPS_MODULE
#include <TinyGPSPlus.h>
#endif

// ------------------------------------------------------------------ types
struct Incident {                 // one crash we heard about
    bool used = false;
    uint32_t dev = 0;             // the crashed box
    uint16_t msg = 0;
    double lat = 0, lon = 0;
    uint8_t flags = 0;
    uint8_t hops = 0;             // relays it went through before reaching us
    double heard_at = 0;
    bool accepted = false;        // we pressed ACCEPT (on the board or on the live map)
    bool declined = false;        // Decline pressed on the live map
    bool relayed = false;         // we passed it on to units further away
    uint32_t others[8]; int n_others = 0;   // other volunteers who accepted
    bool dispatched = false; uint8_t eta = 0;
    uint8_t ack[RQ_ACK_LEN]; bool has_ack = false;   // the station's signed confirmation, once we have it
    double ack_sent_at = -1e9;    // last time we answered the box's resend with it
    uint8_t alert[RQ_ALERT_LEN]; bool has_alert = false;
    uint8_t report[RQ_REPORT_LEN]; bool has_report = false;
};

struct Pending { bool used = false; double at = 0; uint8_t hops = 0; uint8_t len = 0; uint8_t data[RQ_MAX_FRAME]; };
struct Confirm { bool used = false; double until = 0, next = 0; uint8_t pkt[RQ_ACK_LEN]; };
struct Seen { uint8_t type; uint32_t dev; uint16_t msg; uint8_t status; double t; };

// The Arduino IDE / Wokwi writes prototypes for every function in a .ino just
// above the FIRST function in the file. So all types used in function
// signatures (Incident, ...) must be declared above this line, before any function.

// HMAC-SHA256 for resqbox_protocol.h (mbedTLS, built into the ESP32 SDK)
void rq_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *msg, size_t msg_len, uint8_t out[32]) {
    mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), key, key_len, msg, msg_len, out);
}

// ------------------------------------------------------------------ state
static uint8_t KEY[32];
static uint32_t me = 0;                                   // this unit's id
static double lat = 0, lon = 0, kmh = 0, fix_at = -1e9;
static bool have_fix = false, net = false;
static float range_km = 5.0f;
static int max_hops = RQ_MAX_HOPS;
static Incident inc[4];
static Pending pending[6];
static Confirm confirms[4];
static Seen relayed[32]; static int relayed_n = 0;
static uint8_t uploaded[64][8]; static int uploaded_n = 0;   // tags of packets already uploaded
static uint8_t accepts[8][RQ_ACK_LEN]; static int accepts_n = 0;  // carried Accepts (ours and others')
static int focus = -1;                                    // incident shown on the screen
static double beep_until = 0;

Adafruit_SSD1306 oled(128, 64, &Wire, -1);
static bool oled_ok = false;

RqRadio *air = nullptr;
#if RQ_USE_WIFI
RqMqttLink mqtt_link;
#endif
#if RQ_USE_WIFI && RQ_USE_AIR
RqAirRadio air_radio(mqtt_link);
#endif
#if RQ_USE_LORA
RqLoRaRadio lora_radio;
#endif
#if RQ_GPS_MODULE
TinyGPSPlus gps;
HardwareSerial GPSSerial(2);
#endif

static double now_s() { return millis() / 1000.0; }

static uint32_t unix_now() {
#if RQ_USE_WIFI
    uint32_t t = mqtt_link.network_time();
    if (t) return t;
#endif
#if RQ_GPS_MODULE
    if (gps.date.isValid() && gps.time.isValid() && gps.date.year() >= 2024) {
        struct tm tm = {};
        tm.tm_year = gps.date.year() - 1900; tm.tm_mon = gps.date.month() - 1; tm.tm_mday = gps.date.day();
        tm.tm_hour = gps.time.hour(); tm.tm_min = gps.time.minute(); tm.tm_sec = gps.time.second();
        return (uint32_t)mktime(&tm);
    }
#endif
    return 0;
}

static void make_demo_key(uint32_t dev) {
    uint8_t buf[21];
    memcpy(buf, "resqbox-demo-key:", 17);
    rq_put32(buf + 17, dev);
    mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), buf, sizeof buf, KEY);
}

// ------------------------------------------------------------------ geometry
static double rad(double d) { return d * M_PI / 180.0; }
static double dist_km(double la1, double lo1, double la2, double lo2) {
    double dl = rad(la2 - la1), dn = rad(lo2 - lo1);
    double a = sin(dl / 2) * sin(dl / 2) + cos(rad(la1)) * cos(rad(la2)) * sin(dn / 2) * sin(dn / 2);
    return 6371.0 * 2 * atan2(sqrt(a), sqrt(1 - a));
}
static const char *compass(double la1, double lo1, double la2, double lo2) {
    static const char *pts[8] = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};
    double y = sin(rad(lo2 - lo1)) * cos(rad(la2));
    double x = cos(rad(la1)) * sin(rad(la2)) - sin(rad(la1)) * cos(rad(la2)) * cos(rad(lo2 - lo1));
    double b = fmod(atan2(y, x) * 180.0 / M_PI + 360.0, 360.0);
    return pts[(int)((b + 22.5) / 45.0) % 8];
}

// ------------------------------------------------------------------ helpers
static Incident *find_inc(uint32_t dev, uint16_t msg, bool create) {
    for (auto &i : inc) if (i.used && i.dev == dev && i.msg == msg) return &i;
    if (!create) return nullptr;
    Incident *slot = &inc[0];
    for (auto &i : inc) { if (!i.used) { slot = &i; break; } if (i.heard_at < slot->heard_at) slot = &i; }
    *slot = Incident();
    slot->used = true; slot->dev = dev; slot->msg = msg;
    return slot;
}

// Relay at most once per message (and ACK status) every RQ_RELAY_HOLDOFF_S, below the hop limit,
// after a short random wait so two relays do not talk over each other.
static bool maybe_relay(const uint8_t *p, size_t n, uint8_t hops) {
    if (!air || hops + 1 >= max_hops) return false;
    uint8_t type = p[0], status = type == RQ_ACK ? p[11] : 0;
    uint32_t dev = rq_get32(p + 1); uint16_t msg = rq_get16(p + 5);
    double t = now_s();
    for (int i = 0; i < relayed_n; i++) {
        Seen &s = relayed[i];
        if (s.type == type && s.dev == dev && s.msg == msg && s.status == status) {
            if (t - s.t < RQ_RELAY_HOLDOFF_S) return false;
            s.t = t;
            goto queue;
        }
    }
    relayed[relayed_n % 32] = Seen{type, dev, msg, status, t};
    if (relayed_n < 32) relayed_n++;
queue:
    for (auto &q : pending) if (!q.used) {
        q.used = true; q.at = t + 0.3 + (esp_random() % 700) / 1000.0; q.hops = hops + 1;
        q.len = (uint8_t)n; memcpy(q.data, p, n);
        if (type == RQ_ALERT)
            Serial.printf("[vol] RELAY: passing the alert from box %08lX on over LoRa (hop %u)\n", (unsigned long)dev, hops + 1);
        return true;
    }
    return false;
}

static void carry_accept(const uint8_t *p) {
    for (int i = 0; i < accepts_n; i++) if (!memcmp(accepts[i], p, RQ_ACK_LEN)) return;
    memcpy(accepts[accepts_n % 8], p, RQ_ACK_LEN);
    if (accepts_n < 8) accepts_n++;
}

static void beep(double secs) { beep_until = max(beep_until, now_s() + secs); }

// ------------------------------------------------------------------ what the radio heard
static void on_heard(const uint8_t *p, size_t n, uint8_t hops) {
    if (n < RQ_HEADER_LEN + RQ_TAG_LEN) return;
    uint8_t type = p[0];
    if ((type == RQ_ALERT && n != RQ_ALERT_LEN) || (type == RQ_REPORT && n != RQ_REPORT_LEN) ||
        (type == RQ_ACK && n != RQ_ACK_LEN) || type < RQ_ALERT || type > RQ_ACK) return;
    uint32_t dev = rq_get32(p + 1); uint16_t msg = rq_get16(p + 5);
    if (dev == me) return;                                  // our own Accept coming back
    bool relayed_now = maybe_relay(p, n, hops);

    if (type == RQ_ALERT) {
        // A volunteer cannot check a box's tag (it does not know the box's key); the ground
        // station does. The unit shows the alert and passes it on.
        Incident *i = find_inc(dev, msg, false);
        bool fresh = i == nullptr;
        if (!i) i = find_inc(dev, msg, true);
        i->lat = (int32_t)rq_get32(p + 11) / 1e7;
        i->lon = (int32_t)rq_get32(p + 15) / 1e7;
        i->flags = p[19];
        i->hops = hops;
        i->heard_at = now_s();
        memcpy(i->alert, p, n); i->has_alert = true;
        if (relayed_now) i->relayed = true;
        // The box is still resending although the station already confirmed it: it never heard the
        // confirmation (the gateway that got it is far away, outside the dead zone). Answer the
        // resend with the confirmation we carry, so the box stops and shows its green LED.
        if (!fresh && i->has_ack && now_s() - i->ack_sent_at > 4) {
            i->ack_sent_at = now_s();
            for (auto &q : pending) if (!q.used) {
                q.used = true; q.at = now_s() + 0.2 + (esp_random() % 400) / 1000.0; q.hops = 0;
                q.len = RQ_ACK_LEN; memcpy(q.data, i->ack, RQ_ACK_LEN);
                Serial.printf("[vol] box %08lX is still resending: passing it the station's confirmation\n", (unsigned long)dev);
                break;
            }
        }
        if (fresh) {
            double d = have_fix ? dist_km(lat, lon, i->lat, i->lon) : -1;
            Serial.printf("[vol] CRASH ALERT from box %08lX (%s, %u relay hop%s): %.2f km %s. Press ACCEPT to help\n",
                          (unsigned long)dev, i->flags & RQ_F_MANUAL_SOS ? "SOS" : "crash", hops, hops == 1 ? "" : "s",
                          d, have_fix ? compass(lat, lon, i->lat, i->lon) : "?");
            beep(3.0);
            if (focus < 0 || !inc[focus].used || inc[focus].accepted == false) focus = i - inc;
        }
    } else if (type == RQ_REPORT) {
        Incident *i = find_inc(dev, msg, false);
        if (i) { memcpy(i->report, p, n); i->has_report = true; }
    } else {
        uint8_t status = p[11], eta = p[12];
        uint32_t responder = rq_get32(p + 13);
        if (status == RQ_ACK_DISPATCHED) {
            Incident *i = find_inc(dev, msg, false);
            if (i && !i->has_ack) { memcpy(i->ack, p, RQ_ACK_LEN); i->has_ack = true; }
            if (i && !i->dispatched) {
                i->dispatched = true; i->eta = eta;
                Serial.printf("[vol] station confirmed crash %08lX: ambulance dispatched, ETA %u min\n", (unsigned long)dev, eta);
                beep(0.3);
            }
        } else if (status == RQ_ACK_VOLUNTEER_ACCEPTED) {
            carry_accept(p);                                 // the station should learn it too
            Incident *i = find_inc(responder, msg, false);
            if (i) {
                for (int k = 0; k < i->n_others; k++) if (i->others[k] == dev) return;
                if (i->n_others < 8) i->others[i->n_others++] = dev;
                Serial.printf("[vol] another volunteer (%08lX) is going to crash %08lX\n", (unsigned long)dev, (unsigned long)responder);
            }
        }
    }
}

// The station's confirmation came back for something we uploaded: rebroadcast it over LoRa
// (the crashed box is in a dead zone and cannot hear the station directly).
[[maybe_unused]] static void on_station_ack(const uint8_t *p, size_t n) {
    if (n != RQ_ACK_LEN || p[0] != RQ_ACK) return;
    uint32_t dev = rq_get32(p + 1); uint16_t msg = rq_get16(p + 5);
    for (auto &c : confirms) if (c.used && !memcmp(c.pkt, p, n)) return;
    Confirm *slot = &confirms[0];
    for (auto &c : confirms) if (!c.used) { slot = &c; break; }
    slot->used = true; slot->until = now_s() + RQ_CONFIRM_FOR_S; slot->next = now_s();
    memcpy(slot->pkt, p, n);
    Serial.printf("[vol] GATEWAY: station confirmed crash %08lX, broadcasting it over LoRa\n", (unsigned long)dev);
    Incident *i = find_inc(dev, msg, false);
    if (i && p[11] == RQ_ACK_DISPATCHED) {
        if (!i->has_ack) { memcpy(i->ack, p, RQ_ACK_LEN); i->has_ack = true; }
        if (!i->dispatched) { i->dispatched = true; i->eta = p[12]; }
    }
}

// ------------------------------------------------------------------ gateway upload
[[maybe_unused]] static bool already_uploaded(const uint8_t *p, size_t n) {
    const uint8_t *tag = p + n - RQ_TAG_LEN;
    for (int i = 0; i < uploaded_n && i < 64; i++) if (!memcmp(uploaded[i], tag, 8)) return true;
    return false;
}
static void upload(const uint8_t *p, size_t n) {
#if RQ_USE_WIFI
    if (already_uploaded(p, n)) return;
    if (mqtt_link.publish_hex("gw ", p, n)) {
        memcpy(uploaded[uploaded_n % 64], p + n - RQ_TAG_LEN, 8);
        uploaded_n++;
    }
#else
    (void)p; (void)n;
#endif
}
static void gateway_tick() {
    if (!net) return;
    for (auto &i : inc) if (i.used) {
        if (i.has_alert) upload(i.alert, RQ_ALERT_LEN);
        if (i.has_report) upload(i.report, RQ_REPORT_LEN);
    }
    for (int k = 0; k < accepts_n && k < 8; k++) upload(accepts[k], RQ_ACK_LEN);
}

// ------------------------------------------------------------------ ACCEPT
static void accept(Incident &i) {
    uint32_t t = unix_now();
    if (!t) { Serial.println("[vol] no clock yet (network/GPS): try ACCEPT again in a moment"); return; }
    uint8_t a[RQ_ACK_LEN];
    rq_encode_ack(a, KEY, 32, me, i.msg, t, RQ_ACK_VOLUNTEER_ACCEPTED, 0, i.dev);
    if (air) air->send_hops(a, sizeof a, 0);
    carry_accept(a);
    i.accepted = true;
    Serial.printf("[vol] ACCEPTED crash %08lX: signed Accept sent over LoRa, drive to the scene\n", (unsigned long)i.dev);
    beep(0.2);
}

// Accept / Decline pressed for this unit on the live map: the board does it as if its own
// button was pressed (only the board has its key, so only the board can sign the Accept).
[[maybe_unused]] static void map_answer(int what, uint32_t dev, uint16_t msg) {
    Incident *i = find_inc(dev, msg, false);
    if (!i) { Serial.println("[vol] map answer for a crash this unit has not heard: ignored"); return; }
    focus = i - inc;
    if (what == 1 && !i->accepted) {
        Serial.println("[vol] ACCEPT pressed on the live map");
        i->declined = false;
        accept(*i);
    } else if (what == 2 && !i->accepted) {
        i->declined = true;
        beep_until = 0;
        Serial.println("[vol] DECLINE pressed on the live map");
    }
}

// ------------------------------------------------------------------ outputs
static void draw(double t) {
    if (!oled_ok) return;
    oled.clearDisplay();
    oled.setTextColor(SSD1306_WHITE);
    oled.setTextSize(1);
    oled.setCursor(0, 0);
    if (RQ_UNIT_NAME[0]) oled.printf("%.12s %08lX", RQ_UNIT_NAME, (unsigned long)me);
    else oled.printf("resQbox VOL %08lX", (unsigned long)me);
    oled.drawFastHLine(0, 9, 128, SSD1306_WHITE);
    oled.setCursor(0, 12);
    Incident *i = (focus >= 0 && inc[focus].used) ? &inc[focus] : nullptr;
    if (!i) {
        if (have_fix && t - fix_at < 5) oled.printf("%s %.4f,%.4f\n", RQ_USE_AIR ? "MAP" : "GPS", lat, lon);
        else oled.printf("GPS: waiting\n");
        oled.printf(net ? "Net: YES (gateway)\n" : "Net: none (LoRa only)\n");
        oled.printf("LoRa %.0f km, %d hops\n", range_km, max_hops);
#if RQ_USE_WIFI
        oled.printf("%s\n", mqtt_link.status());
#endif
#if RQ_USE_WIFI
        if (mqtt_link.map_quiet()) oled.printf("MAP LINK LOST");
        else
#endif
        oled.printf("Listening for crashes");
    } else {
        double d = have_fix ? dist_km(lat, lon, i->lat, i->lon) : -1;
        const char *dir = have_fix ? compass(lat, lon, i->lat, i->lon) : "";
        oled.printf(i->accepted ? "GOING TO HELP\n" : i->declined ? "DECLINED (map)\n" :
                    (i->flags & RQ_F_MANUAL_SOS ? "SOS NEARBY!\n" : "CRASH NEARBY!\n"));
        oled.setTextSize(2);
        if (d >= 0) oled.printf("%.1fkm %s\n", d, dir); else oled.printf("? km\n");
        oled.setTextSize(1);
        if (i->dispatched) oled.printf("Ambulance ETA %u min\n", i->eta);
        else oled.printf("No ambulance yet\n");
        if (i->n_others) oled.printf("%d other vol. going\n", i->n_others);
        else if (i->hops) oled.printf("via %u hop%s%s\n", i->hops, i->hops == 1 ? "" : "s", i->relayed ? ", relayed" : "");
        else oled.printf(i->relayed ? "Relayed it onward\n" : "\n");
#if RQ_USE_WIFI
        if (mqtt_link.map_quiet()) oled.printf("MAP LINK LOST");
        else
#endif
        oled.printf(i->accepted ? "Drive carefully" : "ACCEPT = go help");
    }
    oled.display();
}

static void leds(double t) {
    bool near = false;
    for (auto &i : inc) if (i.used) near = true;
    digitalWrite(PIN_LED_ALERT, near && fmod(t, 0.6) < 0.3);
    digitalWrite(PIN_LED_GATEWAY, net);
    bool b = t < beep_until && fmod(t, 0.4) < 0.2;
    if (b) tone(PIN_BUZZER, 2000); else noTone(PIN_BUZZER);
}

// ------------------------------------------------------------------ setup / loop
// RESET: forget every crash heard, every queued relay and confirmation; the map parks this
// unit's car again near your car.
static void reset_unit(bool tell_map) {
    for (auto &i : inc) i = Incident();
    for (auto &q : pending) q.used = false;
    for (auto &c : confirms) c.used = false;
    relayed_n = 0; uploaded_n = 0; accepts_n = 0;
    focus = -1; beep_until = 0;
#if RQ_USE_WIFI
    if (tell_map) mqtt_link.publish("vreset");
#endif
    Serial.println(tell_map ? "[vol] RESET: all crashes forgotten, ready for the next one"
                            : "[vol] the live map was reset: all crashes forgotten, ready for the next one");
}

void setup() {
    Serial.begin(115200);
    delay(100);
    Serial.println("\nresQbox volunteer unit (ESP32)");
    pinMode(PIN_LED_ALERT, OUTPUT); pinMode(PIN_LED_GATEWAY, OUTPUT);
    pinMode(PIN_BTN_ACCEPT, INPUT_PULLUP);
    pinMode(PIN_BTN_RESET, INPUT_PULLUP);
    pinMode(PIN_BUZZER, OUTPUT);
    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
    oled_ok = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
    if (oled_ok) { oled.clearDisplay(); oled.setTextColor(SSD1306_WHITE); oled.setCursor(0, 0);
                   oled.print("resQbox volunteer\nstarting..."); oled.display(); }
#if RQ_GPS_MODULE
    GPSSerial.begin(9600, SERIAL_8N1, PIN_GPS_RX, PIN_GPS_TX);
#endif
#if RQ_USE_WIFI
    char hello[48];
    snprintf(hello, sizeof hello, "vhello %.1f %s", (double)RQ_START_KM, RQ_UNIT_NAME);
    mqtt_link.start(RQ_NODE_ID ? RQ_NODE_ID : RQ_NODE_AUTO, hello);
    Serial.println("[radio] Wi-Fi/MQTT link started (id comes once the clock is known)");
#else
    me = RQ_NODE_ID;
#endif
#if RQ_USE_WIFI && RQ_USE_AIR
    air = &air_radio;
#elif RQ_USE_LORA
    air = &lora_radio;
#endif
    if (air) Serial.printf("[radio] %s %s\n", air->name(), air->begin() ? "started" : "FAILED");
    else Serial.println("[radio] no LoRa radio configured!");
}

void loop() {
    static double next_draw = 0;
#if RQ_USE_WIFI && !RQ_USE_AIR
    static double next_pos = 0;
#endif
    static bool btn_down = false; static double btn_since = 0;
    static bool rst_down = false; static double rst_since = 0;
    static bool was_net = false;
    double t = now_s();

#if RQ_USE_WIFI
    if (!me && mqtt_link.node()) {
        me = mqtt_link.node();
        make_demo_key(me);
        Serial.printf("[vol] unit %08lX ready, joining room \"%s\" about %.1f km from the crash box's car\n",
                      (unsigned long)me, RQ_ROOM, (double)RQ_START_KM);
    }
#endif
    if (me && KEY[0] == 0 && KEY[1] == 0) make_demo_key(me);

    // position + network: from the live map (Wokwi) or GPS module + hotspot (real unit)
#if RQ_USE_WIFI && RQ_USE_AIR
    double la, lo, v;
    if (mqtt_link.map_gps(la, lo, v)) {
        lat = la; lon = lo; kmh = v; have_fix = true; fix_at = t;
        net = mqtt_link.map_net; range_km = mqtt_link.map_range_km; max_hops = mqtt_link.map_max_hops;
    }
    if (t - fix_at > 10) net = false;
#else
#if RQ_GPS_MODULE
    while (GPSSerial.available()) gps.encode(GPSSerial.read());
    if (gps.location.isUpdated() && gps.location.isValid()) {
        lat = gps.location.lat(); lon = gps.location.lng(); kmh = gps.speed.kmph(); have_fix = true; fix_at = t;
    }
#endif
#if RQ_USE_WIFI
    net = mqtt_link.server_ok();
    if (net && have_fix && t >= next_pos) {             // tell the map where the real unit is
        char p[48]; snprintf(p, sizeof p, "pos %.6f %.6f", lat, lon);
        mqtt_link.publish(p);
        next_pos = t + 5;
    }
#endif
#endif
    if (net != was_net) {
        Serial.println(net ? "[vol] mobile network: YES, this unit is a gateway now" : "[vol] no mobile network: LoRa only");
        was_net = net;
    }

    // radio in
    uint8_t buf[RQ_MAX_FRAME];
    size_t n;
    if (air && me) while ((n = air->poll(buf)) > 0) on_heard(buf, n, air->last_hops());
#if RQ_USE_WIFI
    RqFrame f;
    while (mqtt_link.pop_ack(f)) on_station_ack(f.data, f.len);
    int what; uint32_t cdev; uint16_t cmsg;
    if (mqtt_link.pop_cmd(what, cdev, cmsg)) {
        if (what == 3) reset_unit(false);
        else map_answer(what, cdev, cmsg);
    }
#endif

    // radio out: delayed relays, confirmation rebroadcasts, gateway uploads
    for (auto &q : pending) if (q.used && t >= q.at) {
        q.used = false;
        if (air) air->send_hops(q.data, q.len, q.hops);
    }
    for (auto &c : confirms) if (c.used) {
        if (t > c.until) c.used = false;
        else if (t >= c.next) { c.next = t + RQ_CONFIRM_REPEAT_S; if (air) air->send_hops(c.pkt, RQ_ACK_LEN, 0); }
    }
    gateway_tick();

    // forget crashes not heard for 10 minutes
    for (int k = 0; k < 4; k++) if (inc[k].used && t - inc[k].heard_at > 600) { inc[k].used = false; if (focus == k) focus = -1; }

    // ACCEPT button (one click)
    bool d = digitalRead(PIN_BTN_ACCEPT) == LOW;
    if (d && !btn_down) { btn_down = true; btn_since = t; }
    else if (!d && btn_down) {
        btn_down = false;
        if (t - btn_since > 0.03) {
            if (focus >= 0 && inc[focus].used && !inc[focus].accepted) accept(inc[focus]);
            else Serial.println("[vol] ACCEPT: no crash to accept right now");
        }
    }

    // RESET button (one click): forget every crash and start again
    bool r = digitalRead(PIN_BTN_RESET) == LOW;
    if (r && !rst_down) { rst_down = true; rst_since = t; }
    else if (!r && rst_down) {
        rst_down = false;
        if (t - rst_since > 0.03) reset_unit(true);
    }

    leds(t);
    if (t >= next_draw) { next_draw = t + 0.3; draw(t); }
    delay(2);
}
