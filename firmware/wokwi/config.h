/*
 * resQbox black box: build settings. Change these for the real board.
 */
#ifndef RESQBOX_CONFIG_H
#define RESQBOX_CONFIG_H

// ---- identity -------------------------------------------------------------
// Device id registered at the ground station. The prototype uses the demo key
// sha256("resqbox-demo-key:" + id) on both sides; a real box gets a random
// 32-byte key written at the factory instead.
#define RQ_DEVICE_ID        0xB0C5F001UL
#define RQ_VEHICLE_TYPE     RQ_V_CAR
#define RQ_OCCUPANTS        2

// ---- radios (pick one or both) ----------------------------------------------
// Wokwi has no LoRa, so the simulator build sends the same signed packets to the
// ground station over Wi-Fi. The real board turns LoRa on (needs RadioLib).
#define RQ_USE_WIFI         1
#define RQ_USE_LORA         0

#define RQ_WIFI_SSID        "Wokwi-GUEST"          // Wokwi's simulated access point
#define RQ_WIFI_PASS        ""
#define RQ_WIFI_CHANNEL     6                      // Wokwi-GUEST is on channel 6 (faster connect)
// Ground station. The live site, or your PC on the same network: "http://192.168.1.20:8000"
#define RQ_SERVER           "https://resqbox-yt5s.onrender.com"
// How the Wi-Fi radio reaches the ground station:
//   1 = MQTT via a public broker (works from Wokwi, whose gateway the hosting edge refuses for HTTPS)
//   0 = HTTPS POST to RQ_SERVER/api/device/uplink (a real board on normal Wi-Fi)
#define RQ_WIFI_VIA_MQTT    1
#define RQ_MQTT_HOST        "broker.hivemq.com"
#define RQ_MQTT_PORT        1883
// Simulation room to show the crash in: open RQ_SERVER + "/?room=" RQ_ROOM in a browser.
#define RQ_ROOM             "wokwi"

// LoRa, 868 MHz module tuned to the India licence-free band 865-867 MHz.
// RQ_LORA_CHIP 1262 = SX1262 (Heltec WiFi LoRa 32 V3, the board in the parts list)
// RQ_LORA_CHIP 1276 = SX1276 (Heltec V2, TTGO / LilyGO LoRa32). Pins below are for the Heltec V3:
// check them against the pinout of the board you actually buy.
#define RQ_LORA_CHIP        1262
#define RQ_LORA_FREQ_MHZ    866.0
#define RQ_LORA_SF          9
#define RQ_LORA_BW_KHZ      125.0
#define RQ_LORA_PIN_CS      8
#define RQ_LORA_PIN_IRQ     14       // DIO1 on SX1262, DIO0 on SX1276
#define RQ_LORA_PIN_RST     12
#define RQ_LORA_PIN_BUSY    13       // SX1262 only
#define RQ_LORA_PIN_SCK     9
#define RQ_LORA_PIN_MISO    11
#define RQ_LORA_PIN_MOSI    10

// ---- detection --------------------------------------------------------------
// 1 = bench profile (1.8 g impact, 4 km/h sudden stop): toy-car tests and Wokwi,
// whose MPU6050 sliders are easy to move a few g. 0 = real-vehicle design targets.
#define RQ_BENCH_PROFILE    1
#define RQ_CANCEL_WINDOW_S  15.0
#define RQ_RETRY_S          10.0     // resend every this many seconds until the station confirms (design: 30)
#define RQ_MAX_RETRIES      60
// SOS button: 0 = one click starts a manual alert (Wokwi: a mouse click is a short press);
// on the real box use 3000 (hold 3 s) so a knock cannot press it. Either way the 15 s cancel
// window runs first, so CANCEL still stops a press by mistake.
#define RQ_SOS_HOLD_MS      0
// Wokwi: one hard hit is enough for a crash, whatever the car is doing. Any slider move that
// makes |a| >= this many g (e.g. accelX to -2 g or +2 g, or Y to 2 g) = CRASH on its own.
// 0 = use the profile's value (bench 6 g, vehicle 12 g), which needs a second sign (sudden stop
// or rollover) for an ordinary impact.
#define RQ_SEVERE_G         2.0

// ---- pins: ESP32 DevKit as wired in Wokwi (diagram.json). On the real LoRa board several of
// these are taken by the radio or the built-in OLED: move them to free pins from its pinout.
#define PIN_I2C_SDA         21       // MPU6050 + SSD1306 OLED share the bus
#define PIN_I2C_SCL         22
#define PIN_GPS_RX          16       // ESP32 RX2 <- GPS TX
#define PIN_GPS_TX          17       // ESP32 TX2 -> GPS RX (not used for now)
#define PIN_BUZZER          2
#define PIN_LED_RED         32
#define PIN_LED_AMBER       33
#define PIN_LED_GREEN       25
#define PIN_BTN_CANCEL      4        // to GND, internal pull-up
#define PIN_BTN_SOS         13       // to GND, internal pull-up

#endif
