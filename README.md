<div align="center">

# 🚑 resQbox

### No-Network Crash Alert System

**If a crash happens where no network exists, and nobody can make a call,<br>resQbox makes the call for the victim: automatically, over radio and satellite,<br>and keeps trying until help confirms.**

[![Live demo](https://img.shields.io/badge/▶%20Live%20demo-resqbox--yt5s.onrender.com-e5484d?style=for-the-badge)](https://resqbox-yt5s.onrender.com/?room=wokwi)
[![Wokwi black box](https://img.shields.io/badge/ESP32%20black%20box-Wokwi%20simulator-2f9e44?style=for-the-badge)](https://wokwi.com/projects/483570152733972481)

![Theme](https://img.shields.io/badge/IIT%20Madras%20Road%20Safety%20Hackathon%202027-Theme%203%3A%20Emergency%20Care-1f6feb?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-WebSocket-009688?style=flat-square&logo=fastapi&logoColor=white)
![LoRa](https://img.shields.io/badge/LoRa-433%20MHz%20(SX1278)-6e40c9?style=flat-square)
![Tests](https://img.shields.io/badge/tests-155%20passing-2ea043?style=flat-square)
![Status](https://img.shields.io/badge/stage-software%20%2B%20Wokwi%20firmware-orange?style=flat-square)

[Live demo](https://resqbox-yt5s.onrender.com/?room=wokwi) ·
[Black box in Wokwi](https://wokwi.com/projects/483570152733972481) ·
[🎬 Demo video](docs/submission/resQbox-demo-video.mp4) ·
[📑 Pitch deck](docs/submission/resQbox-pitch-deck.pdf) ·
[📝 Idea description](docs/submission/resQbox-idea-description.pdf) ·
[The problem](#-the-problem) ·
[How it works](#-how-resqbox-works) ·
[Architecture](#-architecture) ·
[Simulation](#-the-interactive-simulation) ·
[Run it locally](#-run-it-on-your-computer) ·
[Wokwi black box](#-the-black-box-in-the-wokwi-simulator) ·
[Hardware](#-building-the-hardware) ·
[Results](#-results-so-far) ·
[Team](#-team-favela)

<img src="docs/images/sim-real-roads.png" alt="resQbox simulation: a crash inside a no-network zone on the Kolli Hills ghat road, with volunteer vehicles receiving the alert over LoRa" width="900">

<sub>The interactive simulation on the Kolli Hills ghat road (Tamil Nadu). Red areas have no mobile signal. A crashed car's black box has reached three nearby vehicles over LoRa.</sub>

</div>

---

## 📌 At a glance

| | |
|---|---|
| **Team** | Ranjith G, Viroshan S, Muzammil Sahul, Lakshith A |
| **Hackathon** | IIT Madras Road Safety Innovation Challenge & Hackathon 2027 (CoERS, IIT Madras) |
| **Theme** | Theme 3: Emergency Care, post-crash response |
| **Road users** | Car, bus, truck and two-wheeler occupants on hill, forest, border and remote highway roads |
| **Place** | Roads with no mobile coverage. Demo: Kolli Hills ghat road, Namakkal, Tamil Nadu |
| **The idea** | An in-vehicle black box that detects a crash by itself and sends an alert over **LoRa radio** (to nearby vehicles) and over the **mobile network when there is signal, otherwise satellite** (to a ground station that hands off to **112 / 108 / 1033**), resending until help confirms |
| **What's here now** | A complete software prototype (detection logic, packet format in Python + C, simulated LoRa and satellite links, a real ground station, an interactive map simulation, deployed live) and the **real ESP32 firmware** for the crash box and the volunteer unit, running together in the Wokwi simulator on one shared LoRa "air" with the live map |
| **Demo video** | [docs/submission/resQbox-demo-video.mp4](docs/submission/resQbox-demo-video.mp4) (1:55; every scene runs from this repo, [see how](docs/submission/README.md#everything-in-the-video-runs-from-this-repository)) |
| **Pitch deck** | [PDF](docs/submission/resQbox-pitch-deck.pdf) · [PPTX](docs/submission/resQbox-pitch-deck.pptx) (10 slides) |
| **Idea description** | [PDF](docs/submission/resQbox-idea-description.pdf) · [DOCX](docs/submission/resQbox-idea-description.docx) |
| **Hardware files** | [hardware/](hardware/README.md): BOM, wiring, Wokwi design files, firmware, pin map |
| **Next** | Real hardware: ESP32 WROOM-32 + SX1278 Ra-02 (433 MHz) boards, a phone hotspot as the uplink, a 3D-printed case (parts list and wiring below) |

---

## 🚨 The problem

Crashes in India are getting **deadlier**, not just more frequent: **36.3 deaths per 100 accidents in 2024, up from 21.6 in 2005**. On many roads the cause of death is not the crash itself but the time it takes for anyone to find out.

Picture a car that goes off a hairpin bend on a ghat road at night:

- 📵 **There is no mobile signal** on that stretch (hill roads, forests, border highways).
- 😶 **The people inside are unconscious or trapped**, so nobody can pick up a phone.
- 🕳️ **Nobody saw it.** The next vehicle may pass an hour later, or not see the car at all.
- 🚗 Even when someone stops, they have to **drive to a place with signal** before they can call 108.

**Every route to help in India today needs two things: a signal, and a person who can act.** In a dead zone after a serious crash, both are missing.

### What exists today, and the gap

| System | What it does | Why it fails in a dead zone |
|---|---|---|
| **112 ERSS** | Single emergency number for police, fire and ambulance | Needs a phone call, SMS or app, so needs signal and a conscious caller |
| **1033 NHAI helpline** | 24×7 since 2018, covers 1.46 lakh km, about 15,000 calls a day | Same: somebody has to call |
| **NHAI ambulances & patrols** | About 3,000 ambulances and 1,000 patrol vehicles on about 50,000 km, 10-minute response target | The 10-minute clock starts **when the call is accepted** |
| **AIS-140 panic button** | Mandatory in public transport vehicles | Sends over 2G/4G, so silent without coverage, and someone must press it |
| **ATMS cameras & call boxes** | Highway monitoring | Only on instrumented expressways, not ghat or forest roads |
| **Phone satellite SOS** | Emergency SOS by satellite on some phones | Not available in India; a BSNL Inmarsat phone costs about ₹1.34 lakh |

> **The gap:** India has ambulances, helplines and response targets. But in a dead zone, **the 10-minute clock never starts**, because the call is never made.

---

## 💡 Our solution

**resQbox** is a small black box fixed inside the vehicle. When it detects a crash it does not wait for a person or a phone signal:

1. 🧠 **Detects the crash itself** from an accelerometer, gyroscope and GPS (impact, rollover, sudden stop).
2. ⏱️ **Gives the occupants 15 seconds to cancel** (buzzer and flashing LED), so a pothole or a minor knock doesn't call an ambulance.
3. 📡 **Sends a tiny 30-byte signed alert on every path it can reach at once** (the station uses whichever copy arrives first):
   - **LoRa radio, always,** to every equipped vehicle within a few km (buses, trucks, ambulances, cabs). They can **drive to help**, **relay** the alert onward, and **carry a copy** out of the dead zone and upload it the moment they get signal.
   - **Mobile network** straight to the ground station when the car has signal (about 1 s).
   - **Satellite** to the ground station when there is no signal; it works anywhere with a view of the sky.
4. 🏥 **The ground station** checks the signature, merges duplicate copies (the first to arrive counts), hands the case to **112 / 108 / 1033**, sends the nearest ambulance and picks a suitable hospital.
5. 🔁 **The box keeps resending until the ground station confirms.** Only a confirmation signed for that box stops it, so a lost message is never mistaken for a delivered one.
6. ✅ The box shows **"Help is coming, ETA N min"** with a green light, so the occupants know.

### What makes it different

| | Today | With resQbox |
|---|---|---|
| Who raises the alarm | A conscious person with a phone | The vehicle itself |
| Needs mobile signal | Yes | **No.** Uses it when there is signal (~1 s), otherwise LoRa + satellite |
| Delivery | One call, hope it connects | **Resends until signed confirmation** |
| Nearby help | Only if someone happens to pass | **Equipped vehicles within range are alerted in seconds** |
| False alarms | n/a | 2-of-3 sensor vote + 15 s cancel window |
| Tampering / fake alerts | n/a | Every packet carries an HMAC tag; forged alerts are rejected |

---

## ⚙️ How resQbox works

<p align="center"><img src="docs/images/workflow.png" alt="How resQbox works: detect, confirm, alert, spread, receive, dispatch, confirm back" width="100%"></p>

### The seven steps

| # | Step | What happens |
|---|---|---|
| 1 | **Detect** | 100 Hz IMU + GPS. Impact ≥ 4 g, rollover > 60° held for 1.5 s (only if the vehicle was moving), sudden stop from ≥ 20 to ≤ 3 km/h within 4 s. A crash needs **2 of 3**, or one severe impact ≥ 12 g alone. |
| 2 | **Confirm** | Buzzer and red LED for 15 s. **CANCEL** stops everything; **SEND NOW** skips the wait. |
| 3 | **Alert** | A 30-byte flash alert (location, crash type, time) goes out on LoRa, and at the same time on the mobile network if the car has signal (about 1 s) or by satellite if it has none, followed by a 33-byte full report (peak g, speed, tilt, vehicle type, occupants, hazardous cargo, battery). |
| 4 | **Spread** | Every resQbox and volunteer unit within LoRa range shows the alert with distance and direction. Vehicles **relay it automatically** (multi-hop) and **carry a copy** until they reach coverage. Drivers can press **Accept** to drive to help. |
| 5 | **Receive** | The ground station verifies the tag, merges all copies (same message ID) into one case and logs it. |
| 6 | **Dispatch** | Hand-off to 112 / 108 / 1033 with a ready-made payload; nearest free ambulance, trauma-capable hospital for severe crashes; volunteers ranked and the top 2–3 asked first. If nobody is confirmed coming, a human dispatcher is flagged. |
| 7 | **Confirm back** | The station's signed acknowledgement returns the way the alert came: mobile network, satellite, or LoRa through the vehicle that carried the alert. The box stops resending and shows the ETA. |

### Who gets alerted

- **Stage 1, local radio (seconds):** every equipped vehicle within LoRa range, and onward through relays.
- **Stage 2, ranked volunteers (minutes):** the ground station picks the best 2–3 volunteers by distance and type (ambulance, bus, truck first), and moves down the list if nobody accepts.
- **Stage 3, official response:** 112 / 108 / 1033 get the case as soon as **any** copy reaches the station, whether or not a volunteer has accepted.

### Reliability: "keep trying until help confirms"

<p align="center"><img src="docs/images/deadzone.png" alt="With no mobile signal and the sky blocked, a nearby bus relays the alert, carries it to signal and brings the signed confirmation back" width="100%"></p>

- **Same message ID on every retry and every path**, so the station merges copies instead of creating duplicate cases.
- **A volunteer's Accept only shows "help coming".** It is signed with the volunteer's own key, so it can't stop the box from resending. Only the station's confirmation, signed with the box's key, does. The vehicle carrying it back can't forge or change it.
- **The station runs its own clock:** next volunteer after 2 min with no Accept, human dispatcher after 3 min.

### Fail-safes

| If... | Then... |
|---|---|
| The occupants are fine | They press CANCEL in the 15 s window. Nothing is sent. |
| The occupants can't move | It sends by itself after 15 s. |
| There is no crash but someone needs help | Manual **SOS** button. |
| The satellite has no sky view | LoRa relay and store-and-forward carry the alert out. |
| Nobody accepts | The station alerts the next volunteers, then flags a human dispatcher. |
| No other vehicle is around | Satellite still works; the box keeps resending. |
| Main power is cut in the crash | Internal backup battery. |
| GPS is lost | Last good fix is sent, marked as stale. |

---

## 🏗️ Architecture

<p align="center"><img src="docs/images/architecture.png" alt="resQbox architecture: vehicle black box, communication, ground station, emergency services" width="100%"></p>

### Message design: everything fits in tiny packets

LoRa and satellite messaging can only carry a few dozen bytes, so every packet is binary, big-endian and ends with an **8-byte HMAC-SHA256 tag** made with the device's key.

<p align="center"><img src="docs/images/packets.png" alt="Packet layouts: 30-byte flash alert, 33-byte full report, 25-byte acknowledgement" width="100%"></p>

The same format exists in Python (`resqbox/protocol.py`) and in C for the ESP32 (`firmware/include/resqbox_protocol.h`), and a C test checks that both produce **identical bytes**.

---

## 📂 What's in this repository

```
resQbox/
├── resqbox/
│   ├── protocol.py          Packet format: encode, decode, HMAC tag
│   ├── detection.py         Crash detection + 15 s cancel window
│   ├── sensors.py           Simulated 100 Hz IMU + GPS traces (9 scenarios)
│   ├── lora_air.py          Simulated LoRa channel with real time-on-air
│   ├── satsim.py            Simulated satellite link: delay, loss, passes, blocking
│   ├── blackbox.py          Virtual black box
│   ├── volunteer.py         Virtual volunteer vehicle / LoRa gateway
│   ├── ground_station/      Ground station server, store, dispatch, dashboard
│   ├── world/               Interactive map simulation (roads, zones, vehicles, ambulances)
│   ├── sim.py               ▶ python -m resqbox.sim   (interactive simulation)
│   └── demo.py              ▶ python -m resqbox.demo  (scripted stories)
├── firmware/
│   ├── wokwi/                       ESP32 black box firmware + Wokwi project (wiring, GPS stand-in chip)
│   ├── wokwi-volunteer/             ESP32 volunteer unit firmware + Wokwi project (Accept, relay, gateway)
│   ├── include/resqbox_protocol.h   Packet format in C for the ESP32
│   ├── platformio.ini               Build the same firmware for the real board
│   └── test/                        C tests: packets vs Python vectors, detector vs Python
├── scripts/                 Detection report, loss experiment, fake-alert test, test vectors
├── tests/                   155 pytest tests
├── hardware/                BOM (bom.csv), wiring and design-file index, concept renders
├── docs/submission/         Idea description, pitch deck, demo video (hackathon submission)
├── docs/images/             Screenshots and diagrams
├── docs/diagrams/           Source of the diagrams (HTML)
├── render.yaml · Procfile   One-click deploy to Render
├── requirements.txt
└── LICENSE                  MIT (third-party parts keep their own licences)
```

> **Honest labelling.** The ground station, dashboard, detection logic and packet code are real and run as they would in deployment. The ESP32 firmware for the crash box and the volunteer unit is real too: it runs unchanged in the Wokwi simulator and compiles for the real boards, but has not yet run on physical hardware. **Simulated:** the satellite link, the LoRa radio channel, the sensor data, vehicle movement and the 112 / 108 / 1033 hand-off (a mock endpoint that logs a JSON payload). Ambulance bases and hospitals on the map are mock positions. No real control room is ever contacted.

---

## 🗺️ The interactive simulation

**Try it now: [resqbox-yt5s.onrender.com/?room=wokwi](https://resqbox-yt5s.onrender.com/?room=wokwi)**, together with the [black box in Wokwi](https://wokwi.com/projects/483570152733972481) (free hosting: the first visit after a quiet period can take about a minute to wake up).

The simulation puts the whole system on a live map of the **Kolli Hills ghat road**, with real road shapes from OpenStreetMap.

| Crash detected: 15 s to cancel | Alert spreading over LoRa |
|---|---|
| <img src="docs/images/sim-cancel-window.png" alt="Black box cancel window" width="440"> | <img src="docs/images/sim-v0.4-relay-screens.png" alt="Volunteer screens relaying the alert" width="440"> |

### What you can do

| Control | What it shows |
|---|---|
| 🟥 **No-network zones** | Red areas with no mobile signal. When your car drives in, a banner says the black box is active (LoRa + satellite standby). Zone size: small, medium, large, very large. |
| 💥 **Simulate crash** | Pick any vehicle and a crash type: frontal impact, rollover, sudden stop, two-wheeler fall, manual SOS, or a **pothole** (which correctly does *not* trigger). The crash runs through the real detection code. Several crashes can run at once. |
| ⏱️ **Black box display** | Flashing LED, buzzer and a 15 s countdown with **CANCEL (I'm OK)** and **SEND NOW**. Then the live status: SOS → help coming → ETA. |
| 📻 **LoRa range** | Dashed circle around the crash. Terrain sets the range: hilly 2 km, mixed 5 km, open highway 10 km. |
| 🔁 **Multi-hop relay** | Vehicles rebroadcast the alert automatically (up to 4 hops). Coloured lines show each hop. |
| 📱 **Driver screens** | Each vehicle that hears the alert shows distance, direction, crash type and **Accept / Decline**. You press them yourself. Relaying and carrying happen automatically and are shown separately from Accept. |
| ✉️ **Store and forward** | Vehicles carrying a copy upload it the moment they leave the dead zone. |
| 🛰️ **Satellite controls** | Loss slider, number of satellites (fewer = longer gaps between passes; messages wait in the modem), and **Block sky**. |
| 📵 **Turn LoRa off** | Simulates a destroyed antenna on the crashed car. With LoRa off, sky blocked and no signal, nothing gets out, and the simulation shows that honestly. |
| 🚑 **Ground station** | Signature check, merged copies, mock 112 / 108 / 1033 hand-off, nearest ambulance animated on the map with a live ETA, hospital choice, dispatcher flag. |
| ⏳ **Minutes saved & golden hour** | Time to alert with resQbox vs. a "without resQbox" estimate (someone finds the crash, drives to a signal, calls 108). The assumptions are shown on screen. |
| 🚗 **Vehicles** | 2 to 12 other vehicles (buses, vans, lorries, cabs, two-wheelers). |
| 🟢 **Wokwi boards** | Volunteer units running the real firmware in Wokwi appear as cars with a green ring and their own LoRa circle. They hear, relay and Accept alerts together with the map's cars (see [Several boards](#several-boards-the-crash-box-and-volunteer-units-on-one-lora-air)). |
| 📍 **Move your car** | Drag your car, or press *Move on map* and click anywhere: it jumps to the nearest road there and holds, so you can crash it exactly where you want. *Drive on* releases it. |
| 📦 **View packet** | On any black box: the exact 30-byte alert and 33-byte report it puts on the air, byte by byte (hex, field, meaning), plus the station's signed confirmation and every transmission attempt. |
| 📄 **Results / Reset** | One-page Markdown summary of the run; clear everything and start again. |

### A two-minute walkthrough

1. Open the simulation and wait until **your car** (TN-28-BX-2024) enters a **red no-network zone**.
2. Choose *Your car* and **Rollover**, then press **Simulate crash**.
3. The black box starts its **15 s countdown**. Press **SEND NOW** (or wait).
4. Watch the **LoRa circle**: nearby vehicles light up, relay lines appear, driver screens pop up.
5. Press **Block sky** to take the satellite away. The alert still gets out through a vehicle that **carries it** to signal.
6. The ground station dispatches an **ambulance**, which drives on the map, and its **signed confirmation** comes back to your car over LoRa: green LED, *"Help coming, ETA N min"*.
7. Press **Accept** on a driver screen to send a volunteer, then open **Results** for the minutes saved.

Map movement is sped up (Map speed control) so an ambulance drive takes about a minute. ETAs and golden-hour figures are in real-world minutes. Each visitor gets their own simulation (`?room=` in the address; share the full link to let someone watch the same one).

### The classic dashboard

There is also a scripted, multi-process version where every part runs as its own program and talks over real UDP sockets, like separate devices would.

<div align="center">
<img src="docs/images/ground-station-dashboard.png" alt="Ground station dashboard on an OpenStreetMap map" width="860">
</div>

| Story | What you see |
|---|---|
| `main` | Crash, cancel window, alert on LoRa + satellite at 10% loss. The bus accepts, the milk van declines, the cab is told to stand by. Ambulance dispatched, confirmation back to the car. |
| `sat-blocked` | No sky view. The bus carries the alert, uploads it 25 s later, and brings the signed confirmation back over LoRa. The car goes green with no satellite at all. |
| `lossy` | 50% satellite loss each way. The box resends until a confirmation gets through; every duplicate is merged. |
| `no-volunteer` | Every driver declines. The station moves down the list, then raises "dispatcher needed". |
| `false-alarm` | A pothole is ignored, a box knocked over while parked is ignored, and a real crash is cancelled in the window. Nothing is sent. |

---

## 💻 Run it on your computer

You need **Python 3.10 or newer** and **Git**. Everything runs on one laptop, offline if needed (with internet, the map shows real OpenStreetMap tiles and roads).

### Windows (PowerShell)

```powershell
git clone https://github.com/Viroshan2307/resQbox.git
cd resQbox
python -m venv .venv
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m resqbox.sim --open
```

> `python -m pip` is used on purpose: some school and office PCs block `pip.exe` inside a virtual environment, but allow it through Python.

### macOS / Linux

```bash
git clone https://github.com/Viroshan2307/resQbox.git
cd resQbox
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m resqbox.sim --open
```

The simulation opens at **http://127.0.0.1:8000**. Press `Ctrl+C` in the terminal to stop it.

### Other things to run

```powershell
python -m resqbox.demo --open
python -m resqbox.demo --story sat-blocked --open
python -m pytest -q
python scripts/detection_report.py
python scripts/loss_experiment.py --runs 1000
```

`--story` can be `main`, `sat-blocked`, `lossy`, `no-volunteer` or `false-alarm`. While the classic demo is running, `python scripts/send_fake_alert.py` sends forged packets to check they are rejected. The C tests (packets byte for byte, and the firmware crash detector against the Python one) need gcc, g++ and OpenSSL headers: `make -C firmware/test`.

<details>
<summary><b>Run each part as a separate program</b></summary>

```bash
python -m resqbox.lora_air --range-km 5 --sf 9
python -m resqbox.satsim --loss 0.3 --delay 10 60
python -m resqbox.ground_station --profile demo --db resqbox.db
python -m resqbox.volunteer --id 56000101 --policy ask --network-after 30
python -m resqbox.blackbox --scenario rollover --interactive
python -m resqbox.blackbox --sos
```

Ports: dashboard 8000, satellite uplink 9001 / downlink 9002 / control 9003, ground-station satellite terminal 9100, LoRa channel 9200 / control 9201. Use `--profile real` for the real-world timers.

| Timer | Demo profile | Real profile |
|---|---|---|
| Cancel window | 15 s | 15 s |
| Box resend interval | 5 s | 30 s |
| Ask next volunteer if nobody accepted | 20 s | 2 min |
| Flag a human dispatcher | 35 s | 3 min |

</details>

<details>
<summary><b>Deploy your own copy on Render (free)</b></summary>

1. Fork this repository.
2. On [Render](https://render.com): **New → Blueprint**, pick the repository and confirm. Render reads `render.yaml`, installs the requirements and starts `python -m resqbox.sim --host 0.0.0.0 --port $PORT`.
3. When it shows **Live**, open the `https://<name>.onrender.com` address.

Each visitor gets a separate simulation (up to 25 at once, idle ones dropped after 30 minutes; `/healthz` reports how many). A free service sleeps when idle, so open it a few minutes before a presentation. Nothing is stored between restarts.

</details>

---

## 🧪 The black box in the Wokwi simulator

Before the boards arrive, the **real black box firmware** runs in [Wokwi](https://wokwi.com), a free online ESP32 simulator. Same code that will be flashed onto the hardware: it reads a virtual MPU6050 at 100 Hz, parses NMEA from a GPS, runs the crash detector, beeps and counts down 15 s on the OLED, then builds the real signed 30-byte alert and 33-byte report and resends them until the ground station's signed confirmation comes back. The crash appears on the live map.

<p align="center"><img src="docs/images/wokwi-wiring.png" alt="Wokwi wiring: ESP32 DevKit with MPU6050, SSD1306 OLED, GPS stand-in chip, buzzer, red/amber/green LEDs, CANCEL, SOS and RESET buttons" width="100%"></p>

| In Wokwi | On the real board | Why |
|---|---|---|
| ESP32 DevKit | ESP32 WROOM-32 DevKit + SX1278 Ra-02 (433 MHz) | Same firmware; pins in `config.h` |
| MPU6050, OLED, buzzer, LEDs, CANCEL / SOS / RESET buttons | The same parts | Wokwi has all of them |
| **GPS sim** custom chip (`gps-sim.chip.c`) | NEO-6M | Wokwi has no GPS part. **With the live map open, the box takes its GPS from your car (★) on the map**, so it is wherever you place and drive that car. Without the map, this chip sends real NMEA at 9600 baud along the Kolli Hills ghat road; a slider sets the speed, another drops the fix |
| **LoRa "air"** on the live map, over MQTT (`RqAirRadio`) | SX1278 Ra-02 LoRa radio (`radio_lora.h`, RadioLib) | Wokwi has no LoRa part. The box's LoRa packets go to a shared simulated air at its car's position, heard by map vehicles and other Wokwi boards within range (below). The radio layer (`radio.h`) is swappable: set `RQ_USE_LORA 1` for the real board |
| **Wi-Fi uplink** to the ground station, over MQTT (public broker) | Phone hotspot in the prototype; mobile / satellite modem later | Stands in for the mobile network or satellite path. The map decides which: mobile (about 1 s) if your car has signal, otherwise the simulated satellite. MQTT is used because the hosting edge refuses HTTPS from Wokwi's shared gateway (`RQ_WIFI_VIA_MQTT 0` = HTTPS instead) |

The ground station checks every packet from the box exactly as on the other paths: HMAC tag with the box's key, timestamp window, duplicates merged. A forged or altered packet is rejected. The C++ crash detector (`firmware/wokwi/detector.h`) is a line-by-line port of `resqbox/detection.py`, and a test runs all recorded traces through both and checks they agree.

### Run it in your browser

1. Open the live map in its own room: **[resqbox-yt5s.onrender.com/?room=wokwi](https://resqbox-yt5s.onrender.com/?room=wokwi)** (this also wakes the free server).
2. Download this repository (**Code → Download ZIP**) and unzip it.
3. Quickest: open **[our Wokwi project](https://wokwi.com/projects/483570152733972481)** and skip to step 4. Or build it yourself: open **[wokwi.com/projects/new/esp32](https://wokwi.com/projects/new/esp32)**. In the file tabs menu (the ▾ next to the tabs) choose **Upload file(s)…** and select **all 12 files** in `firmware/wokwi/`. Replace `sketch.ino` and `diagram.json` when asked.
4. Press the green ▶ button. The Serial Monitor shows `[mqtt] ground station reachable` (up to a minute if the free server was asleep), then `[gps] using your car's position on the live map`. The OLED shows **MAP** and your car's position and speed.
5. On the map, place your car (★) where you want it, e.g. inside a red **no-network** zone (drag it, or **Move on map**), then press **Drive**. The map decides where the car is; the box just goes along.
6. Make a crash: click the **MPU6050** and drag **accelX to −2 g** (or +2 g, or Y to 2 g: any hard hit of 2 g or more). One hard hit is a crash in the Wokwi build, whether your car is driving or on Hold. Your car stops on the map where it is. Or just **click SOS** for a manual alert.
7. Buzzer and red LED, 15 s countdown on the OLED. Press **CANCEL** for "I'm OK" (nothing is sent), or **SOS** to send now, or wait. Set accelX back to 0.
8. The alert goes out from that spot by the normal paths: LoRa always, plus the mobile network if the car has signal, otherwise **satellite**, with the **LoRa relay** through nearby vehicles (Block sky and LoRa off work too). When the confirmation gets back, the box turns **green: "HELP IS COMING, ETA x min"**.
9. Press **CANCEL** on the box to re-arm it (or **RESET** at any time: the box re-arms and the live map starts again, like its Reset button) and set **accelX back to 0** (the MPU reads 1.00 g at rest; until then the OLED reminds you and detection waits). Your car is back on the road; press **Drive**, and you can crash again as often as you like.

In the Wokwi build one hit of 2 g or more is enough (`RQ_SEVERE_G` in `config.h`) and one click on SOS sends a manual alert (`RQ_SOS_HOLD_MS`). The real box uses the stricter design values: an ordinary impact needs a second sign (sudden stop or rollover), and SOS must be held 3 s. Click **Save** in Wokwi (free account) to get a link you can share with the judges.

> Wokwi in the browser can only reach public websites, so it uses the live site. A real board on the same Wi-Fi as your PC can use your own ground station: set `RQ_SERVER` in `config.h` to `"http://<your PC's IP>:8000"` and start the simulation with `python -m resqbox.sim --host 0.0.0.0`.

---

### Several boards: the crash box and volunteer units on one LoRa "air"

Wokwi has no LoRa part, so the firmware's LoRa radio talks to a **shared simulated air** on the live map instead (`RqAirRadio` in `radio_mqtt.h`). A board's transmission goes out at **its car's position on the map** and is heard by every board and every map vehicle within LoRa range (the map's terrain setting: 2, 5 or 10 km, with packet loss and the relay hop limit). The map's own cars relay, carry and upload exactly as before, so Wokwi boards and simulated cars work together. On the real boards, `RqLoRaRadio` (an SX1278 Ra-02 at 433 MHz) takes its place; the crash logic, packets and retries do not change.

<p align="center"><img src="docs/images/wokwi-volunteer-wiring.png" alt="Wokwi wiring of the volunteer unit: ESP32, SSD1306 OLED, buzzer, red and blue LEDs, ACCEPT and RESET buttons" width="100%"></p>

The **volunteer unit** (`firmware/wokwi-volunteer/`, ESP32 + OLED + buzzer + ACCEPT and RESET buttons + 2 LEDs):

- stays parked its `RQ_START_KM` from your ★ car, wherever you move or drive the car and wherever it crashes (until you drag the unit somewhere yourself)
- hears a crash alert by itself, beeps, and shows how far and which way it is: **"CRASH NEARBY 1.2 km NE"**. The map shows the same alert screen at the same time
- **ACCEPT** (on the board, or Accept on its screen on the map: the map asks the board, which signs it) sends a signed "volunteer accepted" packet over LoRa; the crash box shows **"Help coming (N vol)"** and the unit's car drives to the crash on the map
- **RESET** forgets every crash and parks the unit near your car again
- **relays** alerts (the board says "relayed", the map shows the hop and the feed names the unit), reports, Accepts and confirmations once, with the hop limit, so an alert reaches units out of the box's range
- **gateway:** if its car has mobile signal on the map (blue LED), it uploads what it carries to the ground station and rebroadcasts the station's signed confirmation over LoRa until the crash box hears it. Only that signed confirmation stops the box resending; an Accept only shows "help coming".

**Run 1 crash box + 3 volunteers** (each in its own browser tab):

1. Open the live map: **[resqbox-yt5s.onrender.com/?room=wokwi](https://resqbox-yt5s.onrender.com/?room=wokwi)**.
2. Tab 1: the crash box, as above (our project, or the 12 files of `firmware/wokwi/`). Put your ★ car in a red no-network zone.
3. Tabs 2, 3, 4: a new ESP32 project each, with the 8 files of `firmware/wokwi-volunteer/`. In each tab's `config.h` set **`RQ_START_KM`** to **1.0**, **4.0** and **8.0**, and **`RQ_UNIT_NAME`** to **"Volunteer 1"**, **"Volunteer 2"** and **"Volunteer 3"** (each tab its own name), then press ▶. Each unit appears on the map as a car with a **green ring** and its own LoRa circle, that far from your car, named with your name and the id on its screen (e.g. `Volunteer 1 (5E3A91C4)`). If a tab restarts it gets a new id, and its old copy leaves the map. Drag it anywhere.
4. Crash the box (accelX to −2 g, or click SOS). After the 15 s countdown: the 1 km unit beeps with the distance and direction; the 8 km unit hears it only through a relay (5 km range); a unit with signal uploads it (blue LED).
5. Press **ACCEPT** on a unit: the box shows "Help coming", and the unit's car drives to the crash. When the station's confirmation comes back over LoRa, the box turns green.

Tip: put each Wokwi tab in its own browser window (not hidden behind other tabs). Browsers slow down background tabs; a quiet unit stays on the map, drawn faded, and catches up when you look at it again.

Everything is checked by tests: the units, the crash box and the map's cars hear each other only within range, an Accept must carry the unit's own tag, and the box is confirmed only when a radio actually delivers the confirmation (`tests/test_world_api.py`, `tests/test_firmware.py`).

## 🔧 Building the hardware

> 📁 All hardware files in one place: **[hardware/](hardware/README.md)** (parts list as [`bom.csv`](hardware/bom.csv), wiring, Wokwi design files, firmware, pin map). **Build photos:** the physical boards are not assembled yet, so there are none yet; the device pictures in the deck are labelled concept renders.

The software was built first so the hardware build only has to swap the simulated parts for real ones. The detection code and packet format are written to move to the ESP32 unchanged (the C packet code is already tested byte for byte against Python).

### Prototype parts list (about ₹4,500 – 5,500 for 1 box + 2 volunteer units)

Priced at a local electronics shop (Dec 2026). The prototype uses a **phone hotspot** as the uplink instead of a GSM modem, so there is no SIM module, SIM card or 12 V supply to buy.

**Crash box (about ₹2,000 + antenna)**

| Part | Qty | Purpose | Approx. cost |
|---|---|---|---|
| ESP32 WROOM-32 DevKit (30-pin) | 1 | Brain, Wi-Fi to the phone hotspot | ₹429 |
| SX1278 **Ra-02** LoRa module, **433 MHz** | 1 | LoRa radio | ₹499 |
| 433 MHz LoRa antenna (SMA or spring) | 1 | Range | bought online |
| MPU6050 accelerometer + gyroscope (set to ±16 g) | 1 | Impact and rollover | ₹249 |
| NEO-6M GPS module | 1 | Location and speed | ₹349 |
| SSD1306 0.96" OLED (I2C) | 1 | Countdown and status screen | ₹209 |
| Buzzer, 2 push buttons, red / amber / green LEDs, resistors | set | Cancel window, SOS, status | ₹100 |
| 18650 cell + holder + TP4056 charger | 1 | Backup power | ₹126 |
| Dot board, jumper wires, berg strips | set | Assembly | ₹69 |
| 3D-printed case (PETG or ABS, about 120 × 80 × 40 mm) | 1 | Enclosure, about 200 – 220 g with everything inside | print |

**Volunteer unit (about ₹1,150 each, 2 units)**: ESP32 + Ra-02 + 433 MHz antenna + OLED + buzzer + ACCEPT button + red / blue LEDs. A USB power bank is enough. NEO-6M optional.

**Tests:** a toy or RC car for crash and rollover runs (₹300 – 600).

> ⚠️ **Frequency in India:** 433.05–434.79 MHz and 865–867 MHz are both licence-free for low-power devices. We use **433 MHz Ra-02** modules (what the local shop stocks); keep the transmit power within the legal limit. Never use 915 MHz. The firmware also supports SX1276 (868 MHz) and SX1262 boards: change `RQ_LORA_CHIP` in `config.h`.

### Wiring the black box

<p align="center"><img src="docs/images/wiring.png" alt="Black box wiring: ESP32 WROOM-32 with SX1278 Ra-02 LoRa, MPU6050, OLED, NEO-6M GPS, battery, buzzer, buttons and LEDs" width="100%"></p>

**Ra-02 to ESP32 WROOM (all 3 boards):** NSS → GPIO5, SCK → 18, MISO → 19, MOSI → 23, RST → 14, DIO0 → 26, 3.3 V and GND (3.3 V only: the Ra-02 is not 5 V tolerant). Always fit the antenna before powering the module. The other pins stay as in Wokwi (MPU6050 + OLED on 21/22, GPS on 16/17, buzzer 2, LEDs 32/33/25, CANCEL 4, SOS 13).

**Volunteer unit:** ESP32 + Ra-02 (same pins) + OLED on 21/22 + buzzer 2 + red LED 32 (crash nearby) + blue LED 33 (gateway) + ACCEPT button 4; NEO-6M on 16/17 optional.

<sub>Pins match `firmware/wokwi/config.h` and `firmware/wokwi-volunteer/config.h`. Check them against the pinout of the exact board you buy before soldering. The diagrams are drawn from <code>docs/diagrams/diagrams.html</code>.</sub>

### Firmware plan

- **Toolchain:** Arduino-ESP32 (Arduino IDE or PlatformIO).
- **Libraries:** RadioLib (LoRa), TinyGPSPlus (GPS), an MPU6050 library, mbedTLS (HMAC-SHA256, built into the ESP32 SDK).
- **Port:** ✅ done. `resqbox/detection.py` → `firmware/wokwi/detector.h` (C++, checked against Python), packet code `resqbox_protocol.h` as is. The full firmware already runs in Wokwi (above) and compiles for the ESP32 with Wi-Fi or LoRa (SX1278 Ra-02, SX1276, SX1262). The volunteer unit firmware (`firmware/wokwi-volunteer/`) compiles for Wokwi and for the real Ra-02 + GPS build.
- **Radio:** SF9–SF10, 125 kHz on the road for range; SF7 on the bench for speed. A 30-byte alert takes well under half a second on air at SF9.
- **Uplink:** in the prototype the board joins a **phone hotspot** over Wi-Fi and talks to the ground station over MQTT; this stands in for the mobile modem. Satellite stays simulated by the ground station until a licensed satellite IoT service is chosen (satellite devices need DoT permission in India).

### Build phases

| Phase | Goal |
|---|---|
| 0 | Order parts, set up Arduino-ESP32, team roles |
| 1 | ✅ Software prototype: detection, packets, simulated links, ground station, simulation |
| 2 | Sensors on the bench: read MPU6050 + GPS, run detection on the ESP32 |
| 3 | ✅ in Wokwi (several boards on the shared air). Real: two boards talking over LoRa: alert, Accept, acknowledgement |
| 4 | Full loop: box → LoRa → gateway → ground station → confirmation; toy-car crash tests |
| 5 | Range and reliability tests: distance, terrain, night, rain, packet loss |
| 6 | 3D-printed case, battery backup, power-loss test |
| 7 | Demo video, results table, pitch deck |

### Test plan for the hardware

- 20 crash runs (toy car impact, rollover) and 20 non-crash runs (drops, bumps, braking): detection and false-alarm rate.
- Time from impact to alert, and to confirmation.
- LoRa range in open ground, town and hills; packet loss at each distance.
- Satellite path blocked: does the relay get the alert out and the confirmation back?
- Night and rain runs, and a forged-alert test.
- Every failure goes into the results table, not just the successes.

---

## 📊 Results so far

> These come from the **software prototype and the Wokwi firmware, with simulated data**. They show the logic does what it should; they say nothing yet about real-world accuracy. Real results will come from bench, toy-car and road tests in phases 4–5.

### Crash detection: 20 runs per scenario

| Scenario | Real crash? | Flagged | Decision time |
|---|---|---|---|
| Frontal crash, 60 km/h, 9 g | ✅ yes | **20 / 20** | 1.0 s |
| Rollover, 50 km/h | ✅ yes | **20 / 20** | 2.0 s |
| Two-wheeler fall, 40 km/h | ✅ yes | **20 / 20** | 2.0 s |
| Parked car hit side-on, 13 g | ✅ yes | **20 / 20** | 0.0 s |
| Pothole, 5 g spike | ❌ no | **0 / 20** | – |
| Hard braking, 0.9 g | ❌ no | **0 / 20** | – |
| Speed breaker | ❌ no | **0 / 20** | – |
| Door slam | ❌ no | **0 / 20** | – |
| Box knocked over while parked | ❌ no | **0 / 20** | – (was 20 / 20 false alarms in v0.1; fixed) |

### Delivery under satellite loss: 1,000 crashes per row, real-world timers

| Loss each way | Reached station | Median time to station | Median time to confirmation | 95th percentile | Avg. transmissions |
|---|---|---|---|---|---|
| 0% | **100%** | 35 s | 68 s | 97 s | 2.7 |
| 10% | **100%** | 38 s | 73 s | 120 s | 3.0 |
| 30% | **100%** | 44 s | 89 s | 191 s | 3.8 |
| 50% | **100%** | 54 s | 132 s | 369 s | 5.9 |

Resending until confirmed means even at **50% loss every alert got through**; loss only costs time.

### Security and the simulation

- 🔐 **Fake alerts: 4 / 4 rejected** (wrong key, altered location, unregistered device, truncated packet).
- 🗺️ **Dead-zone rollover with the satellite blocked:** confirmed back at the car through the LoRa relay about **6 s after SEND NOW**.
- ⏳ **Minutes saved** in sample runs: about **19 – 27 minutes** to alert. Golden-hour view: about **54 min** from crash to hospital with resQbox vs. about **81 min** without (based on the on-screen assumptions: 15 min until someone finds the crash, driving to signal at 40 km/h, 3 min call).
- 🧪 **155 automated tests pass**, and the C packet code matches Python byte for byte.
- 📡 **Wokwi, 1 crash box + 3 volunteer units at 1, 4 and 8 km:** the 1 and 4 km units heard the alert directly, the 8 km unit only through a relay; an Accept reached the box ("Help coming"), and the station's confirmation came back over LoRa.

### Known limitations (reported honestly)

- Detection thresholds are design targets and **haven't been validated on a real vehicle**; the sensor traces are synthetic.
- The satellite link is a **model** (delay, loss, size, passes), not a real service, cost or licence.
- A parked car hit by another vehicle only alerts if the impact is **≥ 12 g**.
- With the satellite blocked, LoRa off or no vehicle in range, **nothing gets out** until something changes; the box keeps resending.
- Volunteer units can't verify an alert's tag (only the station holds the keys), so a forged LoRa alert could light up a driver's screen. Public-key signatures would fix this at the cost of bigger packets.
- Demo device keys are derived from the device ID for convenience; real units need a random key provisioned at the factory.
- Ambulance ETAs use mock bases and simple distance-based estimates.
- The physical hardware has **not been built yet**; LoRa range, battery life and crash survival are untested.

### Where it can fail: night, rain and rural roads

None of these has been field-tested yet. This is what we expect, and what the phase 5 tests will measure.

| Condition | What we expect | Risk and what we do about it |
|---|---|---|
| 🌙 **Night** | Detection, LoRa and satellite do not depend on light, so the box itself works the same. | Fewer vehicles on the road at night means **fewer volunteers in LoRa range**; the alert then depends on the satellite link. Volunteers driving to a crash at night on a ghat road is risky, so Accept is optional and the official ambulance is always sent. |
| 🌧️ **Rain** | 433 MHz LoRa loses very little to rain. | Satellite links can weaken in heavy rain (worse in higher-frequency bands), adding delay; the box keeps resending until confirmed. Wet foliage on forest roads can shorten LoRa range. Water entering the case is a risk for the real build (sealed case planned). |
| 🛣️ **Rural and hill roads** | This is the target setting. | **Deep valleys, cliffs and dense forest can block the sky** and shorten LoRa range (we model 2 km in hills vs 10 km in open ground). On a quiet road with no fitted vehicle nearby and the sky blocked, **nothing gets out** until a vehicle comes within range. Early on, few vehicles are fitted, so the LoRa network is thin; the pilot starts with buses that run the road daily. |
| 🏍️ **Two-wheelers** | Falls are detected in simulation (20 / 20). | A rider thrown clear of the bike leaves the box behind; the alert still comes from the bike's location. |
| 🔩 **Low-energy crashes** | A parked car hit below 12 g is not detected. | Manual SOS button; thresholds to be tuned with real crash data. |

---

## 🛡️ Responsible design

| Concern | How resQbox handles it |
|---|---|
| **False alarms** | 2-of-3 sensor vote, rollover only counts when moving, 15 s cancel window, pothole / braking / door slam tested as non-crashes |
| **Trust** | Every packet carries an HMAC tag; the station rejects forged or altered alerts; only the station's signed confirmation stops resending |
| **Privacy** | No continuous tracking: the box sends location **only** after a crash or SOS |
| **Volunteers** | Accepting is optional; helpers are protected by India's Good Samaritan rules; the official ambulance is sent regardless |
| **Power & survival** | Backup battery, mounted away from crumple zones, low-power radio |
| **Deployment** | Start with government buses, trucks and ambulances (they already carry AIS-140 hardware and drive these roads daily), then fleets and private vehicles. Every equipped vehicle is also a relay for everyone else. |

## 🚀 Roadmap

- [x] Packet format in Python and C, with matching test vectors
- [x] Crash detection with false-alarm rejection
- [x] Simulated LoRa and satellite links, store-and-forward, multi-hop relay
- [x] Ground station with dispatch, escalation and live dashboard
- [x] Interactive map simulation, deployed online
- [x] ESP32 firmware running in the Wokwi simulator, alerting the live ground station
- [x] Volunteer unit firmware (Accept, relay, gateway) and several Wokwi boards on one shared LoRa air with the map
- [ ] ESP32 + Ra-02 hardware build, 3D-printed case and toy-car crash tests
- [ ] Field range tests on a ghat road (day, night, rain)
- [ ] Real satellite IoT service (licensed in India)
- [ ] Public-key signatures so volunteer units can verify alerts
- [ ] Integration pilot with a 108 / 1033 control room

## 👥 Team Favela

| Member | Role | Responsibilities |
|---|---|---|
| **Viroshan S** | Team lead · idea & system design · software developer | Original idea, overall architecture, crash-alert workflow, ground station and simulation software, deployment of the live demo |
| **Ranjith G** | Hardware builder · firmware | ESP32 + Ra-02 LoRa black box and volunteer unit build, sensor wiring (MPU6050, GPS), firmware port, bench and toy-car crash tests |
| **Muzammil Sahul** | Pitch & media | Pitch deck (PPT), demo video recording and editing, build photos |
| **Lakshith A** | Research & testing | Sourcing facts and statistics, citations and credits, field test plan (range, night, rain), results table |

## 📚 Credits and sources

**Software:** FastAPI, Uvicorn, Starlette, Pydantic, HTTPX, websockets, paho-mqtt (Eclipse), SQLite, pytest, Leaflet 1.9.4 (BSD-2, vendored), OpenStreetMap tiles and data (© OpenStreetMap contributors, ODbL), OSRM public demo router (road geometry), OpenSSL (C test only). LoRa time-on-air from Semtech AN1200.13. Built with help from Claude (Anthropic).

**Firmware and simulation:** Arduino-ESP32 core (Espressif), RadioLib (Jan Gromeš), TinyGPSPlus (Mikal Hart), Adafruit SSD1306, Adafruit GFX and Adafruit BusIO, PubSubClient (Nick O'Leary), mbedTLS (HMAC-SHA256, in the ESP32 SDK), PlatformIO, the Wokwi ESP32 simulator, and the public HiveMQ MQTT broker (broker.hivemq.com) as the link between Wokwi and the map. The live demo is hosted on Render (free plan).

**Media:** demo video voice-over by Kokoro TTS (kokoro-onnx), edited with FFmpeg; pitch deck built with PptxGenJS; icons are emoji (Noto Color Emoji). Wokwi screen recordings are our own.

**Data:** all sensor traces and crash scenarios are synthetic, generated by `resqbox/sensors.py`; no external dataset is used. Ambulance bases and hospitals on the map are mock positions.

**Licence:** our code is under the [MIT licence](LICENSE); third-party parts keep their own.

**Facts used in the problem statement:** CoERS, IIT Madras (hackathon page); PIB / News on AIR (14 Sep 2026); Business Standard (13 Aug 2026); IHMCL ATMS material; BIRAC AIS-140 material; howtosurvive.in; TechPP / Ovantica; Gizmochina. The figures are as reported by these sources at the time of writing.

---

<div align="center">

**resQbox: because in a dead zone, the 10-minute clock never starts.**

[▶ Open the live simulation](https://resqbox-yt5s.onrender.com/?room=wokwi) · [▶ Run the black box in Wokwi](https://wokwi.com/projects/483570152733972481)

</div>
