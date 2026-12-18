/*
 * resQbox black box firmware (ESP32).
 *
 * Runs unchanged in the Wokwi simulator and on the real board:
 *   MPU6050 (100 Hz)  -> crash detector (detector.h, same logic as resqbox/detection.py)
 *   GPS NEO-6M (NMEA) -> speed for the sudden-stop and rollover checks, crash position
 *   crash -> buzzer + red LED + 15 s countdown on the OLED; CANCEL = "I'm OK"
 *   no cancel -> signed alert (30 B) + full report (33 B) in resqbox_protocol.h format,
 *                resent every RQ_RETRY_S until the ground station's signed confirmation
 *                arrives -> green LED, "help is coming, ETA x min"
 *   hold SOS 3 s -> manual alert (same countdown; SOS again = send now)
 *
 * Radios are behind radio.h: Wi-Fi in Wokwi (no LoRa there), LoRa on the real board.
 * Settings are in config.h. Wiring is in diagram.json (and docs/images/wokwi-wiring.png).
 */
#include <Arduino.h>
#include <Wire.h>
#include <TinyGPSPlus.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "mbedtls/md.h"
#include "esp_system.h"

#include "config.h"
#include "resqbox_protocol.h"
#include "detector.h"
#include "radio.h"
#if RQ_USE_WIFI && RQ_WIFI_VIA_MQTT
#include "radio_mqtt.h"
#elif RQ_USE_WIFI
#include "radio_wifi.h"
#endif
#if RQ_USE_LORA
#include "radio_lora.h"
#endif

// Types used in function signatures come before the first function, so the prototypes
// the Arduino IDE generates for .ino files compile.
enum BoxState { ARMED, COUNTDOWN, SENDING, CONFIRMED, CANCELLED, BEACON };

// ------------------------------------------------------------------ crypto
void rq_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *msg, size_t msg_len, uint8_t out[32]) {
    mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), key, key_len, msg, msg_len, out);
}

static uint8_t KEY[32];

// Prototype key: sha256("resqbox-demo-key:" + device id, big-endian), as protocol.demo_key() in Python.
static void make_demo_key(uint32_t dev) {
    uint8_t buf[21];
    memcpy(buf, "resqbox-demo-key:", 17);
    rq_put32(buf + 17, dev);
    mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), buf, sizeof buf, KEY);
}

// ------------------------------------------------------------------ hardware
Adafruit_SSD1306 oled(128, 64, &Wire, -1);
TinyGPSPlus gps;
HardwareSerial GPSSerial(2);

RqRadio *radios[3];
int n_radios = 0;
#if RQ_USE_WIFI && RQ_WIFI_VIA_MQTT
RqMqttLink mqtt_link;
RqMqttUplink wifi_radio(mqtt_link, 0, RQ_USE_AIR ? "hello air" : "hello");
#if RQ_USE_AIR
RqAirRadio air_radio(mqtt_link);      // the box's LoRa on the simulated shared air
#endif
#elif RQ_USE_WIFI
RqWifiUplink wifi_radio;
#endif
#if RQ_USE_LORA
RqLoRaRadio lora_radio;
#endif

static bool imu_ok = false, oled_ok = false;

static void mpu_write(uint8_t reg, uint8_t val) {
    Wire.beginTransmission(0x68); Wire.write(reg); Wire.write(val); Wire.endTransmission();
}

static bool mpu_begin() {
    Wire.beginTransmission(0x68); Wire.write(0x75);              // WHO_AM_I
    if (Wire.endTransmission(false) != 0) return false;
    Wire.requestFrom(0x68, 1);
    uint8_t who = Wire.available() ? Wire.read() : 0;
    mpu_write(0x6B, 0x00);   // wake up
    mpu_write(0x1A, 0x03);   // digital low-pass ~44 Hz
    mpu_write(0x1C, 0x18);   // accelerometer +-16 g (2048 LSB/g): crashes go well past 2 g
    Serial.printf("[imu] MPU6050 WHO_AM_I=0x%02X\n", who);
    return who == 0x68 || who == 0x98 || who == 0x70;   // MPU6050 / clones
}

// Mount the board flat with the MPU6050 x axis pointing to the front of the vehicle.
static bool mpu_read(float &ax, float &ay, float &az) {
    Wire.beginTransmission(0x68); Wire.write(0x3B);
    if (Wire.endTransmission(false) != 0) return false;
    if (Wire.requestFrom(0x68, 6) != 6) return false;
    int16_t x = (Wire.read() << 8) | Wire.read();
    int16_t y = (Wire.read() << 8) | Wire.read();
    int16_t z = (Wire.read() << 8) | Wire.read();
    ax = x / 2048.0f; ay = y / 2048.0f; az = z / 2048.0f;
    return true;
}

// ------------------------------------------------------------------ state
static const char *STATE_NAME[] = {"ARMED", "COUNTDOWN", "SENDING", "CONFIRMED", "CANCELLED", "BEACON"};

static RqCrashDetector det(RQ_BENCH_PROFILE ? RqDetectorConfig::bench() : RqDetectorConfig());
static RqCancelWindow window;
static BoxState state = ARMED;
static RqCrashEvent evt;
static uint8_t crash_flags = 0;
static double state_since = 0;

static uint16_t msg_id = 0;
static uint32_t t_sent = 0;           // unix time in the packets (time of the first send)
static int retries = 0;
static double next_tx = 0;
static uint8_t eta_min = 0;
static double confirmed_at = 0;
static bool volunteer_coming = false;
static uint32_t volunteer_ids[8];        // distinct volunteers who accepted this crash
static int n_volunteers = 0;

static double lat = 0, lon = 0, speed_kmh = 0;
static bool have_fix = false;
static double last_fix_at = -1e9;
static double map_fix_at = -1e9;
static bool need_release = false;    // re-armed while the MPU still reads a hit: wait until it is back to normal     // last GPS fix taken from your car on the live map (simulator)
static float last_g = 1.0f;

static double now_s() { return millis() / 1000.0; }

static uint32_t unix_now() {
    if (gps.date.isValid() && gps.time.isValid() && gps.date.year() >= 2024) {
        struct tm tm = {};
        tm.tm_year = gps.date.year() - 1900; tm.tm_mon = gps.date.month() - 1; tm.tm_mday = gps.date.day();
        tm.tm_hour = gps.time.hour(); tm.tm_min = gps.time.minute(); tm.tm_sec = gps.time.second();
        setenv("TZ", "UTC0", 1); tzset();
        return (uint32_t)mktime(&tm) + (uint32_t)(gps.time.age() / 1000);
    }
    for (int i = 0; i < n_radios; i++) {
        uint32_t t = radios[i]->network_time();
        if (t) return t;
    }
    return (uint32_t)(millis() / 1000);   // no time source yet: the station will flag it as stale
}

static void enter(BoxState s) {
    state = s;
    state_since = now_s();
    Serial.printf("[box] state -> %s\n", STATE_NAME[s]);
}

static void print_hex(const char *label, const uint8_t *p, size_t n) {
    Serial.printf("[pkt] %s (%u B): ", label, (unsigned)n);
    for (size_t i = 0; i < n; i++) Serial.printf("%02x", p[i]);
    Serial.println();
}

// ------------------------------------------------------------------ crash -> alert
static void on_crash(uint8_t flags) {
    crash_flags = flags;
    window.start(now_s(), RQ_CANCEL_WINDOW_S);
    Serial.printf("[box] CRASH DETECTED flags=0x%02X peak=%.2f g tilt=%.0f deg detect=%d ms\n",
                  flags, evt.peak_g, evt.tilt_deg, evt.detect_ms());
    enter(COUNTDOWN);
}

static void transmit() {
    uint8_t a[RQ_ALERT_LEN], r[RQ_REPORT_LEN];
    if (t_sent < 1700000000UL) t_sent = unix_now();   // no clock at the first send: try again now
    uint8_t flags = crash_flags;
    if (!have_fix || now_s() - last_fix_at > 5) flags |= RQ_F_GPS_STALE;
    rq_encode_alert(a, KEY, 32, RQ_DEVICE_ID, msg_id, t_sent, (int32_t)lround(lat * 1e7), (int32_t)lround(lon * 1e7),
                    flags, (uint8_t)retries, (uint8_t)min(retries, 255));
    double peak = evt.peak_g, spd = evt.speed_before_kmh;
    rq_encode_report(r, KEY, 32, RQ_DEVICE_ID, msg_id, t_sent + 1,
                     (uint16_t)min(65535L, lround(peak * 100)), (uint16_t)min(65535L, lround(spd * 10)),
                     (uint8_t)min(255L, lround(evt.tilt_deg)), RQ_VEHICLE_TYPE, RQ_OCCUPANTS, 0,
                     (uint8_t)max(15, 100 - retries), (uint8_t)min(255L, lround(evt.min_speed_after_kmh)),
                     (uint16_t)min(65535, evt.detect_ms()), (uint8_t)retries, (uint8_t)min(retries, 255));
    print_hex(retries ? "alert (resend)" : "alert", a, sizeof a);
    print_hex("report", r, sizeof r);
    for (int i = 0; i < n_radios; i++) {
        radios[i]->send(a, sizeof a);
        radios[i]->send(r, sizeof r);
    }
    next_tx = now_s() + RQ_RETRY_S;
}

static void start_sending() {
    msg_id = (uint16_t)(esp_random() & 0xFFFF);
    t_sent = unix_now();
    retries = 0;
    volunteer_coming = false;
    n_volunteers = 0;
    enter(SENDING);
    transmit();
}

// A packet came back over a radio: the station's confirmation, or a volunteer's Accept.
static void on_packet(const uint8_t *p, size_t n) {
    if (n != RQ_ACK_LEN || p[0] != RQ_ACK) return;
    uint32_t dev = rq_get32(p + 1);
    uint16_t msg = rq_get16(p + 5);
    uint8_t status = p[11], eta = p[12];
    uint32_t responder = rq_get32(p + 13);
    if (dev == RQ_DEVICE_ID && msg == msg_id) {
        // Only a confirmation signed with OUR key (i.e. by the ground station) stops the resending.
        if (!rq_verify(KEY, 32, p, n)) { Serial.println("[box] confirmation with a bad tag: ignored"); return; }
        if (status == RQ_ACK_DISPATCHED && (state == SENDING || state == BEACON)) {   // (a repeat is ignored)
            eta_min = eta;
            confirmed_at = now_s();
            Serial.printf("[box] station CONFIRMED: ambulance dispatched, ETA %u min. Resending stopped.\n", eta);
            enter(CONFIRMED);
        }
    } else if (status == RQ_ACK_VOLUNTEER_ACCEPTED && responder == RQ_DEVICE_ID && msg == msg_id &&
               (state == SENDING || state == BEACON || state == CONFIRMED)) {
        // a nearby driver accepted (signed with their own key, which the box cannot check: it only
        // shows "help coming"; only the station's signed confirmation stops the resending)
        for (int i = 0; i < n_volunteers; i++) if (volunteer_ids[i] == dev) return;
        if (n_volunteers < 8) volunteer_ids[n_volunteers++] = dev;
        volunteer_coming = true;
        Serial.printf("[box] volunteer %08lX accepted: help coming (%d volunteer%s)\n",
                      (unsigned long)dev, n_volunteers, n_volunteers == 1 ? "" : "s");
    }
}

// ------------------------------------------------------------------ buttons
struct Button {
    int pin; bool down = false; double since = 0; bool fired = false;
    explicit Button(int p) : pin(p) {}
    // returns 1 on a short press (on release), 2 once when held past hold_ms
    int update(double t, int hold_ms) {
        bool d = digitalRead(pin) == LOW;
        int r = 0;
        if (d && !down) { down = true; since = t; fired = false; }
        else if (d && down && !fired && hold_ms > 0 && (t - since) * 1000 >= hold_ms) { fired = true; r = 2; }
        else if (!d && down) { down = false; if (!fired && (t - since) > 0.03) r = 1; }
        return r;
    }
};
static Button btn_cancel(PIN_BTN_CANCEL), btn_sos(PIN_BTN_SOS), btn_reset(PIN_BTN_RESET);

// ------------------------------------------------------------------ outputs
static void leds_and_buzzer(double t) {
    bool blink = fmod(t, 0.5) < 0.25;
    bool red = false, amber = false, green = false, buzz = false;
    switch (state) {
        case ARMED:     green = fmod(t, 3.0) < 0.1; break;                       // heartbeat
        case COUNTDOWN: red = blink; buzz = blink; break;
        case SENDING:   red = fmod(t, 1.0) < 0.5; amber = volunteer_coming; buzz = fmod(t, 4.0) < 0.15; break;
        case CONFIRMED: green = true; buzz = (t - confirmed_at) < 0.6; break;   // short tone
        case CANCELLED: amber = blink; break;
        case BEACON:    red = fmod(t, 5.0) < 0.2; break;
    }
    digitalWrite(PIN_LED_RED, red);
    digitalWrite(PIN_LED_AMBER, amber);
    digitalWrite(PIN_LED_GREEN, green);
    static bool buzzing = false;
    if (buzz != buzzing) {
        if (buzz) tone(PIN_BUZZER, state == CONFIRMED ? 1760 : 2400);
        else noTone(PIN_BUZZER);
        buzzing = buzz;
    }
}

static void flag_text(uint8_t f, char *out) {
    out[0] = 0;
    if (f & RQ_F_IMPACT) strcat(out, "IMPACT ");
    if (f & RQ_F_ROLLOVER) strcat(out, "ROLL ");
    if (f & RQ_F_SUDDEN_STOP) strcat(out, "STOP ");
    if (f & RQ_F_MANUAL_SOS) strcat(out, "SOS ");
}

static void draw(double t) {
    if (!oled_ok) return;
    char fl[40];
    oled.clearDisplay();
    oled.setTextColor(SSD1306_WHITE);
    oled.setTextSize(1);
    oled.setCursor(0, 0);
    oled.printf("resQbox     %s", STATE_NAME[state]);
    oled.drawFastHLine(0, 9, 128, SSD1306_WHITE);
    oled.setCursor(0, 12);
    switch (state) {
        case ARMED:
            if (have_fix && t - last_fix_at < 5)
                oled.printf("%s %.4f,%.4f\n%3.0f km/h", t - map_fix_at < 3 ? "MAP" : "GPS", lat, lon, speed_kmh);
            else oled.printf("GPS: no fix\n");
            if (need_release) oled.printf("|a| %.2fg: set MPU\naccelX back to 0\n", last_g);
            else oled.printf("  |a| %.2fg\ntilt %3.0f deg\n", last_g, det.tilt_deg);
            oled.printf("%s\n", n_radios ? radios[0]->status() : "no radio");
            oled.printf(RQ_SOS_HOLD_MS ? "Hold SOS 3s = alert" : "SOS click = alert");
            break;
        case COUNTDOWN: {
            flag_text(crash_flags, fl);
            oled.printf("CRASH: %s\n", fl);
            oled.setTextSize(3);
            oled.setCursor(40, 24);
            oled.printf("%2d", (int)ceil(window.remaining(t)));
            oled.setTextSize(1);
            oled.setCursor(0, 50);
            oled.printf("CANCEL=I'm OK SOS=now");
            break;
        }
        case SENDING:
            oled.setTextSize(2);
            oled.printf("SOS #%d\n", retries + 1);
            oled.setTextSize(1);
            if (volunteer_coming) oled.printf("Help coming (%d vol)\n", n_volunteers);
            else oled.printf("Waiting for station\n");
            oled.printf("%s\n", n_radios ? radios[0]->status() : "no radio");
            oled.printf("next try in %ds", (int)max(0.0, ceil(next_tx - t)));
            break;
        case CONFIRMED: {
            double left = eta_min - (t - confirmed_at) / 60.0;
            oled.printf("HELP IS COMING\n");
            oled.setTextSize(2);
            if (left > 0) oled.printf("ETA %.0fmin\n", ceil(left)); else oled.printf("ARRIVING\n");
            oled.setTextSize(1);
            if (n_volunteers) oled.printf("+ %d volunteer(s)\nCANCEL = re-arm", n_volunteers);
            else oled.printf("Ambulance dispatched\nCANCEL = re-arm");
            break;
        }
        case CANCELLED:
            oled.printf("Cancelled by driver.\nLogged on the box,\nnothing was sent.");
            break;
        case BEACON:
            oled.printf("Retries stopped\n(battery floor).\nBeacon only.\nCANCEL = re-arm");
            break;
    }
    oled.display();
}

// ------------------------------------------------------------------ setup / loop
void setup() {
    Serial.begin(115200);
    delay(100);
    Serial.println("\nresQbox black box firmware (ESP32)");
    pinMode(PIN_LED_RED, OUTPUT); pinMode(PIN_LED_AMBER, OUTPUT); pinMode(PIN_LED_GREEN, OUTPUT);
    pinMode(PIN_BTN_CANCEL, INPUT_PULLUP); pinMode(PIN_BTN_SOS, INPUT_PULLUP); pinMode(PIN_BTN_RESET, INPUT_PULLUP);
    pinMode(PIN_BUZZER, OUTPUT);
    make_demo_key(RQ_DEVICE_ID);
    if (RQ_SEVERE_G > 0) det.cfg.severe_impact_g = RQ_SEVERE_G;
    Serial.printf("[box] device %08lX, %s profile, cancel window %.0f s, retry every %.0f s\n",
                  (unsigned long)RQ_DEVICE_ID, RQ_BENCH_PROFILE ? "bench" : "vehicle", RQ_CANCEL_WINDOW_S, RQ_RETRY_S);
    Serial.printf("[box] CRASH = |a| >= %.1f g (one hard hit), or %.1f g + sudden stop / rollover. "
                  "SOS: %s. At rest the MPU reads 1.00 g (accel X 0, Y 0, Z 1)\n",
                  det.cfg.severe_impact_g, det.cfg.impact_g, RQ_SOS_HOLD_MS ? "hold 3 s" : "one click");

    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
    Wire.setClock(400000);
    imu_ok = mpu_begin();
    if (!imu_ok) Serial.println("[imu] MPU6050 NOT found: check wiring (SDA 21, SCL 22)");
    oled_ok = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
    if (!oled_ok) Serial.println("[oled] SSD1306 not found (box works without it)");
    GPSSerial.begin(9600, SERIAL_8N1, PIN_GPS_RX, PIN_GPS_TX);

#if RQ_USE_WIFI
    radios[n_radios++] = &wifi_radio;
#endif
#if RQ_USE_WIFI && RQ_WIFI_VIA_MQTT && RQ_USE_AIR
    radios[n_radios++] = &air_radio;
#endif
#if RQ_USE_LORA
    radios[n_radios++] = &lora_radio;
#endif
    for (int i = 0; i < n_radios; i++)
        Serial.printf("[radio] %s %s\n", radios[i]->name(), radios[i]->begin() ? "started" : "FAILED");
    enter(ARMED);
}

void loop() {
    static uint32_t next_imu_us = 0, next_draw_ms = 0;
    double t = now_s();

    // GPS. In the simulator with the live map open, the box is fitted in your car on the map and
    // reads its position and speed from there (the map is the world). Otherwise: the GPS module (NMEA).
    for (int i = 0; i < n_radios; i++) {
        double la, lo, v;
        if (radios[i]->map_gps(la, lo, v)) {
            if (t - map_fix_at > 30) Serial.println("[gps] using your car's position on the live map");
            lat = la; lon = lo; speed_kmh = v;
            have_fix = true; last_fix_at = map_fix_at = t;
            det.update_gps(t, speed_kmh);
        }
    }
    bool map_gps = t - map_fix_at < 3;
    while (GPSSerial.available()) gps.encode(GPSSerial.read());
    if (!map_gps && gps.location.isUpdated() && gps.location.isValid()) {
        lat = gps.location.lat(); lon = gps.location.lng();
        have_fix = true; last_fix_at = t;
    }
    if (!map_gps && gps.speed.isUpdated() && gps.location.isValid()) {
        speed_kmh = gps.speed.kmph();
        det.update_gps(t, speed_kmh);
    }

    // IMU at 100 Hz -> detector
    uint32_t us = micros();
    if (imu_ok && (int32_t)(us - next_imu_us) >= 0) {
        next_imu_us = us + 10000;
        float ax, ay, az;
        if (mpu_read(ax, ay, az)) {
            last_g = sqrtf(ax * ax + ay * ay + az * az);
            // Wokwi keeps the MPU slider where you left it: after a re-arm, an old -2 g is not a new crash
            if (need_release && last_g < det.cfg.impact_g) {
                need_release = false;
                Serial.println("[box] sensor back to normal: crash detection on");
            }
            if (!need_release && det.update(t, ax, ay, az, &evt) && state == ARMED) on_crash(evt.flags);
        }
    }

    // buttons
    int c = btn_cancel.update(t, 0), s = btn_sos.update(t, RQ_SOS_HOLD_MS);
    if (state == COUNTDOWN && c == 1 && window.cancel(t)) {
        Serial.println("[box] driver pressed CANCEL: logged, nothing sent");
        enter(CANCELLED);
    } else if (state == COUNTDOWN && s == 1) {
        Serial.println("[box] SEND NOW pressed");
        start_sending();
    } else if (state == ARMED && (s == 2 || (RQ_SOS_HOLD_MS == 0 && s == 1))) {
        evt = RqCrashEvent{t, false, 0, RQ_F_MANUAL_SOS, last_g, det.tilt_deg, speed_kmh, speed_kmh};
        Serial.println("[box] SOS pressed: manual alert (CANCEL in the next 15 s stops it)");
        on_crash(RQ_F_MANUAL_SOS);
    } else if ((state == CONFIRMED || state == BEACON) && c == 1) {
        Serial.println("[box] reset by CANCEL: armed again");
        det.reset();
        enter(ARMED);
    }

    // RESET: whatever the box is doing, stop and arm again; the live map starts again too
    if (btn_reset.update(t, 0) == 1) {
        Serial.println("[box] RESET pressed: stopped, armed again (the live map is reset too)");
        for (int i = 0; i < n_radios; i++) radios[i]->note("reset");
        det.reset();
        volunteer_coming = false; n_volunteers = 0; retries = 0;
        if (last_g >= det.cfg.impact_g) need_release = true;
        enter(ARMED);
    }

    // state machine
    if (state == COUNTDOWN && window.tick(t) == RQ_EXPIRED) {
        Serial.println("[box] cancel window expired, nobody pressed CANCEL: sending");
        start_sending();
    } else if (state == SENDING && t >= next_tx) {
        if (retries >= RQ_MAX_RETRIES) enter(BEACON);
        else { retries++; transmit(); }
    } else if (state == CANCELLED && t - state_since > 4) {
        det.reset();
        enter(ARMED);
    }

    uint8_t buf[RQ_MAX_FRAME];
    for (int i = 0; i < n_radios; i++) {
        size_t n;
        while ((n = radios[i]->poll(buf)) > 0) on_packet(buf, n);
    }

    // tell the live map: an impact stops your car there (then the GPS speed drops: sudden-stop vote),
    // and when the box is armed again your crashed car may drive on
    static double hit_told = -1e9;
    static BoxState told_state = CANCELLED;
    if (state == ARMED && det.has_impact && t - det.last_impact_t < 1 && t - hit_told > 3) {
        hit_told = t;
        for (int i = 0; i < n_radios; i++) radios[i]->note("hit");
    }
    if (state == ARMED && told_state != ARMED) {
        for (int i = 0; i < n_radios; i++) radios[i]->note("armed");
        if (last_g >= det.cfg.impact_g) {
            need_release = true;
            Serial.printf("[box] armed, but the MPU still reads %.2f g: set accelX back to 0 (normal is 1.00 g)\n", last_g);
        }
    }
    told_state = state;

    leds_and_buzzer(t);
    // 4 screen updates a second; none while the radio is in a TLS handshake (see radio.h)
    if (millis() >= next_draw_ms && !rq_net_busy) { next_draw_ms = millis() + 250; draw(t); }
    delay(1);
}
