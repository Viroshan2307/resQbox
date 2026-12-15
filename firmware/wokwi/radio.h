/*
 * Radio layer. The main sketch only sees RqRadio: queue a signed packet to
 * send, poll for packets that came back (station confirmations, volunteer
 * Accepts). Wi-Fi (Wokwi, bench) and LoRa (real board) implement it, so the
 * crash logic and packet format do not change when the radio does.
 */
#ifndef RESQBOX_RADIO_H
#define RESQBOX_RADIO_H

#include <Arduino.h>

#define RQ_MAX_FRAME 40

// True while a radio is busy with a slow network exchange (TLS handshake). The sketch skips
// OLED refreshes meanwhile: in the Wokwi simulator, drawing the screen over I2C costs a lot of
// simulated CPU, and a handshake that runs too slowly gets dropped by the server.
static volatile bool rq_net_busy = false;

struct RqFrame {
    uint8_t len;
    uint8_t data[RQ_MAX_FRAME];
};

class RqRadio {
public:
    virtual ~RqRadio() {}
    virtual const char *name() const = 0;
    virtual bool begin() = 0;
    // Queue one packet. Never blocks the detector loop.
    virtual bool send(const uint8_t *pkt, size_t len) = 0;
    // Copy one received packet into out (max RQ_MAX_FRAME). Returns its length, 0 if none.
    virtual size_t poll(uint8_t *out) = 0;
    // One-line status for the screen, e.g. "Wi-Fi ok" or "LoRa SF9".
    virtual const char *status() const = 0;
    // Position for the live map (display only, unsigned). Called often; send it sparingly.
    virtual void telemetry(double lat, double lon, double kmh) { (void)lat; (void)lon; (void)kmh; }
    // Unix time from the network, 0 if unknown.
    virtual uint32_t network_time() const { return 0; }
};

#endif
