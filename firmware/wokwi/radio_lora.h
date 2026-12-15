/*
 * LoRa radio for the real board (ESP32 + SX1262 or SX1276, 868 MHz module tuned
 * to the India licence-free band 865-867 MHz; pick the chip in config.h). Not used in Wokwi, which has no LoRa.
 * Needs the RadioLib library (tested to compile with RadioLib 7.1.2). Packets are the same signed bytes as over Wi-Fi;
 * volunteer units and the LoRa gateway hear them, and the station's signed
 * confirmation comes back over the air (relayed by a volunteer or the gateway).
 *
 * Status: written for the real board, compiled but NOT yet tested on hardware.
 */
#ifndef RESQBOX_RADIO_LORA_H
#define RESQBOX_RADIO_LORA_H

#include <SPI.h>
#include <RadioLib.h>
#include "radio.h"
#include "config.h"

// Set from the radio's packet interrupt (DIO1 / DIO0) when a packet has arrived (a free function so
// IRAM_ATTR places it correctly; an inline class member does not link on the ESP32).
static volatile bool rq_lora_received = false;
static void IRAM_ATTR rq_lora_isr() { rq_lora_received = true; }

class RqLoRaRadio : public RqRadio {
public:
#if RQ_LORA_CHIP == 1262
    RqLoRaRadio() : mod(RQ_LORA_PIN_CS, RQ_LORA_PIN_IRQ, RQ_LORA_PIN_RST, RQ_LORA_PIN_BUSY), lora(&mod) {}
#else
    RqLoRaRadio() : mod(RQ_LORA_PIN_CS, RQ_LORA_PIN_IRQ, RQ_LORA_PIN_RST, RADIOLIB_NC), lora(&mod) {}
#endif

    const char *name() const override { return "LoRa"; }

    bool begin() override {
        SPI.begin(RQ_LORA_PIN_SCK, RQ_LORA_PIN_MISO, RQ_LORA_PIN_MOSI, RQ_LORA_PIN_CS);
        int st = lora.begin(RQ_LORA_FREQ_MHZ, RQ_LORA_BW_KHZ, RQ_LORA_SF);
        if (st != RADIOLIB_ERR_NONE) {
            snprintf(stat, sizeof stat, "LoRa error %d", st);
            return false;
        }
        lora.setPacketReceivedAction(rq_lora_isr);
        lora.startReceive();
        snprintf(stat, sizeof stat, "LoRa SF%d %.0f MHz", RQ_LORA_SF, RQ_LORA_FREQ_MHZ);
        return true;
    }

    // Prototype: transmit inline (an alert is ~0.2 s on air at SF9), then listen again.
    // Frame = 1 hop-count byte (outside the signed packet, so relays can count hops) + packet.
    bool send(const uint8_t *pkt, size_t len) override {
        if (len + 1 > RQ_MAX_FRAME) return false;
        uint8_t frame[RQ_MAX_FRAME];
        frame[0] = 0;
        memcpy(frame + 1, pkt, len);
        int st = lora.transmit(frame, len + 1);
        lora.startReceive();
        return st == RADIOLIB_ERR_NONE;
    }

    size_t poll(uint8_t *out) override {
        if (!rq_lora_received) return 0;
        rq_lora_received = false;
        size_t n = lora.getPacketLength();
        uint8_t frame[RQ_MAX_FRAME];
        if (n < 2 || n > RQ_MAX_FRAME || lora.readData(frame, n) != RADIOLIB_ERR_NONE) { lora.startReceive(); return 0; }
        lora.startReceive();
        memcpy(out, frame + 1, n - 1);
        return n - 1;
    }

    const char *status() const override { return stat; }

private:
    Module mod;
#if RQ_LORA_CHIP == 1262
    SX1262 lora;
#else
    SX1276 lora;
#endif
    char stat[24] = "LoRa off";
};

#endif
