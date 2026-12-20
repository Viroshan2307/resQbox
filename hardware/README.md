# resQbox hardware

Everything a reviewer needs for the hardware side of the proof of concept.

> **Stage, stated plainly:** the firmware is real and runs in the Wokwi ESP32 simulator against our live ground station, and it compiles for the real boards (ESP32 WROOM-32 + SX1278 Ra-02, 433 MHz). **The physical boards have not been built yet**, so there are no build photos yet. The pictures in `images/` are concept renders of the finished device, not photos. Build photos will be added here when the parts are assembled (see the build phases in the main README).

| What | Where |
|---|---|
| Parts list with prices (BOM) | [`bom.csv`](bom.csv) and the [main README](../README.md#-building-the-hardware) (about ₹2,000 per crash box, ₹1,150 per volunteer unit) |
| Wiring diagram, crash box (real build) | [`../docs/images/wiring.png`](../docs/images/wiring.png) |
| Wiring, crash box in Wokwi | [`../docs/images/wokwi-wiring.png`](../docs/images/wokwi-wiring.png), design file [`../firmware/wokwi/diagram.json`](../firmware/wokwi/diagram.json) |
| Wiring, volunteer unit in Wokwi | [`../docs/images/wokwi-volunteer-wiring.png`](../docs/images/wokwi-volunteer-wiring.png), design file [`../firmware/wokwi-volunteer/diagram.json`](../firmware/wokwi-volunteer/diagram.json) |
| Pin map | [`../firmware/wokwi/config.h`](../firmware/wokwi/config.h), [`../firmware/wokwi-volunteer/config.h`](../firmware/wokwi-volunteer/config.h) |
| Crash box firmware | [`../firmware/wokwi/`](../firmware/wokwi/) (`sketch.ino`, `detector.h`, radio drivers) |
| Volunteer unit firmware | [`../firmware/wokwi-volunteer/`](../firmware/wokwi-volunteer/) |
| Packet format in C | [`../firmware/include/resqbox_protocol.h`](../firmware/include/resqbox_protocol.h), tested byte for byte against Python in [`../firmware/test/`](../firmware/test/) |
| Build for the real board | [`../firmware/platformio.ini`](../firmware/platformio.ini) (set `RQ_USE_LORA 1` in `config.h`) |
| GPS stand-in chip for Wokwi | [`../firmware/wokwi/gps-sim.chip.c`](../firmware/wokwi/gps-sim.chip.c) |
| Concept renders (not photos) | [`images/concept-device-cased.png`](images/concept-device-cased.png), [`images/concept-device-bare.png`](images/concept-device-bare.png) |

## Ra-02 to ESP32 (all boards)

NSS → GPIO5, SCK → 18, MISO → 19, MOSI → 23, RST → 14, DIO0 → 26, 3.3 V and GND. The Ra-02 is 3.3 V only. Fit the antenna before powering it. Use 433.05–434.79 MHz (licence-free in India for low-power devices) and keep transmit power within the legal limit.

Crash box, other pins: MPU6050 + OLED on I2C 21/22, GPS on 16/17, buzzer 2, LEDs 32/33/25, CANCEL 4, SOS 13, RESET 27.
Volunteer unit: OLED 21/22, buzzer 2, red LED 32, blue LED 33, ACCEPT 4, RESET 27, GPS 16/17 optional.

<p align="center"><img src="images/concept-device-cased.png" width="420" alt="Concept render of the finished resQbox crash box (not a photo)"><br><sub>Concept render of the finished box, not built yet.</sub></p>
