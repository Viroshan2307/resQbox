/*
 * resQbox volunteer unit: build settings. One per volunteer vehicle.
 * In Wokwi, open this project in several tabs and give each a different RQ_START_KM.
 */
#ifndef RESQBOX_VOL_CONFIG_H
#define RESQBOX_VOL_CONFIG_H

// ---- identity ---------------------------------------------------------------
// 0 = make a fresh id at every start (5Exxxxxx; Wokwi: each tab is a different volunteer).
// A real unit gets a fixed id and a random factory key instead of the demo key.
#define RQ_NODE_ID          0
#define RQ_DEVICE_ID        0        // (used by the shared radio code for the crash box only)
// Your name for this unit, shown on the live map, its alert screens, the feed and the black box
// panel as e.g. "Volunteer 1 (5EDE5B81)". Give each Wokwi tab its own: "Volunteer 1", "Volunteer 2"...
// (letters, digits, spaces; up to 24). A restarted tab with the same name replaces its old copy,
// so never give two tabs the same name.
#define RQ_UNIT_NAME        ""            // e.g. "Volunteer 1"; empty = "Volunteer unit 5EDE5B81"

// ---- where this volunteer starts (Wokwi) -------------------------------------
// The unit appears on the live map as a parked car about this far (straight line) from your ★ car.
// Run 3 tabs with 1, 4 and 8: with the default 5 km LoRa range the 8 km one only hears the crash
// through a relay. Drag it on the map or press Drive like any car.
#define RQ_START_KM         1.0

// ---- radios -------------------------------------------------------------------
// Wokwi: Wi-Fi + MQTT; LoRa on the simulated shared air; GPS and "has mobile network" come from the
// live map. Real unit: RQ_USE_AIR 0, RQ_USE_LORA 1 (SX1278 Ra-02), RQ_GPS_MODULE 1, and Wi-Fi via a
// phone hotspot (RQ_USE_WIFI 1) makes it a gateway whenever the hotspot has internet.
#define RQ_USE_WIFI         1
#define RQ_USE_AIR          1
#define RQ_USE_LORA         0
#define RQ_GPS_MODULE       0

#define RQ_WIFI_SSID        "Wokwi-GUEST"
#define RQ_WIFI_PASS        ""
#define RQ_WIFI_CHANNEL     6
#define RQ_MQTT_HOST        "broker.hivemq.com"
#define RQ_MQTT_PORT        1883
// Simulation room: the crash box and every volunteer tab must use the same room.
#define RQ_ROOM             "wokwi"

// ---- LoRa (real unit): ESP32 WROOM-32 + SX1278 Ra-02, 433 MHz (same as the crash box) ----
#define RQ_LORA_CHIP        1278
#define RQ_LORA_FREQ_MHZ    433.5
#define RQ_LORA_SF          9
#define RQ_LORA_BW_KHZ      125.0
#define RQ_LORA_PIN_CS      5
#define RQ_LORA_PIN_IRQ     26
#define RQ_LORA_PIN_RST     14
#define RQ_LORA_PIN_BUSY    -1
#define RQ_LORA_PIN_SCK     18
#define RQ_LORA_PIN_MISO    19
#define RQ_LORA_PIN_MOSI    23
#define RQ_MAX_HOPS         3        // real unit (Wokwi: the map's "Relay hops" setting)

// ---- behaviour (same values as the map simulation, resqbox/world/engine.py) ----
#define RQ_RELAY_HOLDOFF_S  15.0     // re-relay the same message at most this often
#define RQ_CONFIRM_REPEAT_S 5.0      // rebroadcast the station's confirmation this often...
#define RQ_CONFIRM_FOR_S    120.0    // ...for this long

// ---- pins (ESP32 DevKit, as wired in diagram.json) ----
#define PIN_I2C_SDA         21       // SSD1306 OLED
#define PIN_I2C_SCL         22
#define PIN_GPS_RX          16       // real unit: NEO-6M TX -> ESP32 16
#define PIN_GPS_TX          17
#define PIN_BUZZER          2
#define PIN_LED_ALERT       32       // red: a crash nearby
#define PIN_LED_GATEWAY     33       // blue: this unit has mobile network (uploads for others)
#define PIN_BTN_ACCEPT      4        // green ACCEPT button
#define PIN_BTN_RESET       27       // grey RESET button: forget all crashes, start again

#endif
