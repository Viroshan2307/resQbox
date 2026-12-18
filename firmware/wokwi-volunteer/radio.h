/*
 * Radio layer. The main sketch only sees RqRadio: queue a signed packet to
 * send, poll for packets that came back (station confirmations, volunteer
 * Accepts). Implementations:
 *   radio_mqtt.h  RqMqttUplink  satellite / mobile modem stand-in (Wokwi, over MQTT)
 *                 RqAirRadio    LoRa on the simulated shared air (Wokwi, over MQTT)
 *   radio_lora.h  RqLoRaRadio   real LoRa chip (SX1278 Ra-02 433 MHz, or SX1276 / SX1262)
 *   radio_wifi.h  RqWifiUplink  HTTPS uplink (a real board on normal Wi-Fi)
 * so the crash logic and packet format do not change when the radio does.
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
    // LoRa-style frames carry a hop count outside the signed packet, so relays can count hops.
    // A radio without hops (a modem uplink) only sends hop 0.
    virtual bool send_hops(const uint8_t *pkt, size_t len, uint8_t hops) { return hops == 0 && send(pkt, len); }
    // Hop count of the packet the last poll() returned.
    virtual uint8_t last_hops() const { return 0; }
    // Short unsigned note for the live map: "hit" (impact felt, the car stops) or "armed".
    virtual void note(const char *what) { (void)what; }
    // Simulator only: a GPS fix taken from your car on the live map (the map is the world).
    // True once per new fix. Real radios never have one; the box then uses its own GPS.
    virtual bool map_gps(double &lat, double &lon, double &kmh) { (void)lat; (void)lon; (void)kmh; return false; }
    // Unix time from the network, 0 if unknown.
    virtual uint32_t network_time() const { return 0; }
};

#endif
