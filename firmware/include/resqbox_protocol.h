/*
 * resQbox packet format, C side (ESP32 firmware). Must stay byte-identical
 * to resqbox/protocol.py; firmware/test/test_protocol.c checks it against
 * firmware/test/test_vectors.h (generated from the Python encoder).
 *
 * All integers big-endian. Integrity tag = first 8 bytes of
 * HMAC-SHA256(device_key, all preceding bytes).
 *
 * The HMAC is provided by the caller through rq_hmac_sha256() so the same
 * header builds with mbedTLS on the ESP32 and with OpenSSL on a laptop.
 */
#ifndef RESQBOX_PROTOCOL_H
#define RESQBOX_PROTOCOL_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#define RQ_TAG_LEN     8
#define RQ_HEADER_LEN  11
#define RQ_ALERT_LEN   30
#define RQ_REPORT_LEN  33
#define RQ_ACK_LEN     25

enum rq_type   { RQ_ALERT = 0x01, RQ_REPORT = 0x02, RQ_ACK = 0x03 };
enum rq_flags  { RQ_F_IMPACT = 0x01, RQ_F_ROLLOVER = 0x02, RQ_F_SUDDEN_STOP = 0x04,
                 RQ_F_GPS_STALE = 0x08, RQ_F_MANUAL_SOS = 0x10 };
enum rq_ack    { RQ_ACK_RECEIVED = 1, RQ_ACK_DISPATCHED = 2, RQ_ACK_VOLUNTEER_ACCEPTED = 3,
                 RQ_ACK_VOLUNTEER_STANDBY = 4 };
enum rq_vehicle{ RQ_V_UNKNOWN = 0, RQ_V_TWO_WHEELER = 1, RQ_V_CAR = 2, RQ_V_BUS = 3,
                 RQ_V_TRUCK = 4, RQ_V_AUTO_RICKSHAW = 5 };

/* Implemented by the platform: full 32-byte HMAC-SHA256. */
void rq_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *msg, size_t msg_len, uint8_t out[32]);

static inline uint8_t *rq_put8(uint8_t *p, uint8_t v)   { *p++ = v; return p; }
static inline uint8_t *rq_put16(uint8_t *p, uint16_t v) { *p++ = v >> 8; *p++ = v; return p; }
static inline uint8_t *rq_put32(uint8_t *p, uint32_t v) { *p++ = v >> 24; *p++ = v >> 16; *p++ = v >> 8; *p++ = v; return p; }
static inline uint16_t rq_get16(const uint8_t *p) { return (uint16_t)(p[0] << 8 | p[1]); }
static inline uint32_t rq_get32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }

static inline uint8_t *rq_header(uint8_t *p, uint8_t type, uint32_t dev, uint16_t msg, uint32_t time) {
    p = rq_put8(p, type); p = rq_put32(p, dev); p = rq_put16(p, msg); return rq_put32(p, time);
}

static inline void rq_seal(const uint8_t *key, size_t key_len, uint8_t *buf, size_t body_len) {
    uint8_t mac[32];
    rq_hmac_sha256(key, key_len, buf, body_len, mac);
    memcpy(buf + body_len, mac, RQ_TAG_LEN);
}

/* Returns 1 if the tag matches. Constant-time compare. */
static inline int rq_verify(const uint8_t *key, size_t key_len, const uint8_t *buf, size_t len) {
    uint8_t mac[32], diff = 0;
    if (len <= RQ_TAG_LEN) return 0;
    rq_hmac_sha256(key, key_len, buf, len - RQ_TAG_LEN, mac);
    for (int i = 0; i < RQ_TAG_LEN; i++) diff |= mac[i] ^ buf[len - RQ_TAG_LEN + i];
    return diff == 0;
}

/* lat_e7/lon_e7 = degrees * 1e7, rounded. */
static inline size_t rq_encode_alert(uint8_t out[RQ_ALERT_LEN], const uint8_t *key, size_t key_len,
        uint32_t dev, uint16_t msg, uint32_t time, int32_t lat_e7, int32_t lon_e7,
        uint8_t flags, uint8_t seq, uint8_t retry) {
    uint8_t *p = rq_header(out, RQ_ALERT, dev, msg, time);
    p = rq_put32(p, (uint32_t)lat_e7); p = rq_put32(p, (uint32_t)lon_e7);
    p = rq_put8(p, flags); p = rq_put8(p, seq); p = rq_put8(p, retry);
    rq_seal(key, key_len, out, (size_t)(p - out));
    return RQ_ALERT_LEN;
}

static inline size_t rq_encode_report(uint8_t out[RQ_REPORT_LEN], const uint8_t *key, size_t key_len,
        uint32_t dev, uint16_t msg, uint32_t time, uint16_t peak_g_x100, uint16_t speed_kmh_x10,
        uint8_t tilt_deg, uint8_t vehicle, uint8_t occupants, uint8_t hazardous, uint8_t battery_pct,
        uint8_t min_speed_after_kmh, uint16_t detect_ms, uint8_t seq, uint8_t retry) {
    uint8_t *p = rq_header(out, RQ_REPORT, dev, msg, time);
    p = rq_put16(p, peak_g_x100); p = rq_put16(p, speed_kmh_x10); p = rq_put8(p, tilt_deg);
    p = rq_put8(p, vehicle); p = rq_put8(p, occupants); p = rq_put8(p, hazardous); p = rq_put8(p, battery_pct);
    p = rq_put8(p, min_speed_after_kmh); p = rq_put16(p, detect_ms); p = rq_put8(p, seq); p = rq_put8(p, retry);
    rq_seal(key, key_len, out, (size_t)(p - out));
    return RQ_REPORT_LEN;
}

static inline size_t rq_encode_ack(uint8_t out[RQ_ACK_LEN], const uint8_t *key, size_t key_len,
        uint32_t dev, uint16_t msg, uint32_t time, uint8_t status, uint8_t eta_min, uint32_t responder) {
    uint8_t *p = rq_header(out, RQ_ACK, dev, msg, time);
    p = rq_put8(p, status); p = rq_put8(p, eta_min); p = rq_put32(p, responder);
    rq_seal(key, key_len, out, (size_t)(p - out));
    return RQ_ACK_LEN;
}

#endif
