# resQbox: No-Network Crash Alert System (software prototype)

resQbox is an in-vehicle black box that detects a crash by itself and calls for help over
**LoRa radio** (nearby equipped vehicles) and **satellite** (a ground station that hands the
alert to 112 / 108 / 1033), so help is called even where there is no phone signal.

This repository is the **software side**, built before the hardware arrives. Everything
runs on one laptop: the black box and the volunteer vehicles are virtual, the radio
channel and the satellite link are simulated, and the ground station and dashboard are
the real thing. The detection logic and the packet format are written to move onto
the ESP32 boards unchanged (the C packet encoder is already checked byte for byte
against the Python one).

> **What is simulated, and said so everywhere:** the satellite link (a Python simulator
> with delay, loss and a size limit), the LoRa channel, the sensor data, and the
> 112 / 108 / 1033 hand-off (a mock endpoint that logs a JSON payload). No real
> control room is contacted.

## Interactive simulation (v0.3): the one to show judges

```powershell
python -m pip install -r requirements.txt
python -m resqbox.sim --open
```

This opens a live map of the Kolli Hills ghat road at http://127.0.0.1:8000:

- **Red areas are no-network zones.** Your car (★, orange) drives up the ghat; when it
  enters a red area a banner says the resQbox black box is active. Buses, vans, lorries,
  cabs and a two-wheeler drive around with their own resQbox units.
- **Simulate crash:** pick any vehicle and a crash type (impact, rollover, sudden stop,
  two-wheeler fall, manual SOS, or a pothole that should NOT count). The crash runs
  through the real detection code first. Several crashes can run at once.
- **Black box display:** red flashing LED, buzzer, 15 s countdown with **CANCEL (I'm OK)**
  and **SEND NOW**. Nobody presses anything for 15 s and it sends by itself.
- **LoRa, 5 km:** the dashed blue circle. Every equipped vehicle inside it gets a driver
  screen with distance, direction arrow, **Accept** and **Decline** (you press them).
  The first Accept tells the others to stand by and turns the box LED amber.
- **Store and forward:** every vehicle that heard the alert (✉ badge) carries a copy and
  uploads it the moment it drives out of the red area; the station's signed
  confirmation is then broadcast back over LoRa.
- **Satellite (simulated):** loss slider, number of satellites (fewer satellites = longer
  gaps between passes; messages wait in the modem), and Block sky.
- **Ground station:** checks the signature, merges duplicate copies, hands off to 112 /
  108 / 1033 (mock, payloads viewable), sends the nearest free ambulance (animated on the
  map with a live ETA), picks a trauma-capable hospital for high-severity crashes, and
  flags a human dispatcher if no volunteer is known to be coming.
- **Minutes saved and golden hour:** per crash, the alert time compared with a
  "without resQbox" baseline (someone finds the crash, drives to a signal, calls 108).
  The baseline numbers are assumptions and are shown on screen.
- **Results** opens a one-page Markdown summary for the README and deck; **Reset** clears everything.
- **Environment (v0.4):** number of other vehicles (2 to 12), LoRa range by terrain
  (hilly 2 km, mixed 5 km, open highway 10 km: typical real-world ballparks for
  vehicle-mounted 868 MHz radios, not guarantees), relay hops (1 = direct only, up to 4),
  and the size of the no-network zones (small, medium (default), large, very large).
- **Multi-hop relay:** vehicles that hear an alert re-broadcast it automatically (at most
  once per 15 s per message, up to the hop limit), so it can travel further than one
  radio's range. Coloured lines on the map show each hop. The hop count travels in the
  radio frame header, outside the signed packet, so relays cannot alter the alert.
- **Relaying is separate from Accept:** the driver screens show "relaying automatically"
  and "carrying alert copy / uploaded" on their own. Accept only means "I will drive to
  help". The ground station sends an ambulance as soon as any copy reaches it, whether
  or not a volunteer has accepted.
- **Turn LoRa off** on a crashed car's black box simulates a destroyed antenna. With LoRa
  off, the sky blocked and no mobile signal, nothing gets out: the box keeps retrying and
  the station receives nothing. That is shown, not hidden.
- The black box counts down the ETA the station sent, so it matches the station's live ETA.

Movement on the map is sped up (Map speed, default 15x) so an ambulance drive takes
about a minute; ETAs and golden-hour figures are in real-world minutes. The cancel
window, retries and satellite delays run in real seconds.

**Roads:** when the browser has internet, it asks the public OSRM router for the real
OpenStreetMap road between the waypoints and caches it (`resqbox/world/roads_cache.json`).
Offline, an approximate zig-zag path is used and the map says so. Ambulance bases and
hospitals are mock positions. The older dashboard is still at http://127.0.0.1:8000/classic.

## Put it on a public website (Render, free plan)

The interactive simulation is one Python process (FastAPI + WebSocket), so it runs on any
host that keeps a Python web service running and supports WebSockets. The repo includes
a `render.yaml` blueprint for [Render](https://render.com):

1. Push this folder to a GitHub repository.
2. On Render: **New > Blueprint**, pick the repository, and confirm. Render reads
   `render.yaml`, installs `requirements.txt` and starts
   `python -m resqbox.sim --host 0.0.0.0 --port $PORT`.
3. When the deploy shows **Live**, open the `https://<name>.onrender.com` address.

Without the blueprint, a plain **New > Web Service** works with the same settings:
build `python -m pip install -r requirements.txt`, start
`python -m resqbox.sim --host 0.0.0.0 --port $PORT`. A `Procfile` is included for hosts
that use one.

**Several viewers:** every visitor gets their own simulation. The page adds `?room=<id>`
to its address; share that full link to let someone watch the same simulation. Rooms
with nobody watching are dropped after 30 minutes, and at most 25 run at once
(`RESQBOX_MAX_ROOMS`). `/healthz` reports how many are running.

**Free plan limits:** a free Render service goes to sleep when nobody has used it for a
while, and the first visit after that takes up to about a minute to wake it. Open the
site a few minutes before a presentation. Nothing is stored between restarts (each
simulation lives in memory). Map tiles come from OpenStreetMap and road shapes from the
public OSRM demo router; both are fine for a demo but are not meant for heavy traffic.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m resqbox.demo --open                           # opens http://127.0.0.1:8000
```

The demo starts the LoRa channel, the satellite simulator, the ground station, the
volunteer vehicles and then the black box, and crashes the car about 6 seconds later.
`Ctrl+C` stops everything.

| Story | Command | What you see |
|---|---|---|
| Main | `python -m resqbox.demo` | Crash, 15 s cancel window, alert on LoRa + satellite (10% loss). Bus accepts, milk van declines, cab is told to stand by. Ambulance dispatched (mock), confirmation back to the car, green light. |
| Satellite blocked | `--story sat-blocked` | No sky view. The bus accepts over LoRa, carries the alert, and uploads it when it reaches coverage 25 s later. The station hands the bus its signed confirmation, the bus broadcasts it over LoRa, and the car goes green with no satellite at all. |
| Heavy loss | `--story lossy` | 50% satellite loss each way. The box resends every 5 s until a confirmation gets through; every duplicate is merged into one alert. |
| Nobody accepts | `--story no-volunteer` | Drivers decline. The station moves down the volunteer list, then raises a red "dispatcher needed" banner. |
| False alarms | `--story false-alarm` | A pothole is ignored, the box knocked onto its side while parked is ignored, and a real crash is cancelled by the driver in the 15 s window. Nothing is sent. |

On the dashboard you can change satellite loss or block the satellite live, and press
**Accept (app)** next to a volunteer to simulate a phone-app accept.

## How it fits together

```
 virtual black box ──LoRa (sim)──▶ volunteer nodes ──(reach network: HTTP)──┐
   │  detection + cancel window       Accept/Decline, store & forward         │
   │                                                                          ▼
   └──satellite uplink (sim: delay, loss, 50 B limit)──────────────▶  GROUND STATION
   ◀──satellite downlink: "received, ambulance dispatched, ETA"────── FastAPI + SQLite
                                                                      verify HMAC, de-duplicate,
                                                                      dispatch (mock 112/108/1033),
                                                                      rank volunteers, escalate
                                                                      ──WebSocket──▶ dashboard (Leaflet/OSM)
```

| Folder / module | What it is |
|---|---|
| `resqbox/protocol.py` | Packet format: 30-byte flash alert, 33-byte full report, 25-byte acknowledgement. Encoder, decoder, truncated HMAC-SHA256 tag. |
| `resqbox/detection.py` | Impact, rollover and sudden-stop checks, two-of-three vote (or one severe impact), 5 s pre-crash buffer, 15 s cancel window. Rollover only counts if the vehicle was moving (≥10 km/h in the 10 s before the tilt, or no GPS fix to tell). No numpy, written to port to C. |
| `resqbox/sensors.py` | Simulated 100 Hz IMU + 1 Hz GPS traces for 9 scenarios; CSV load/save for real recordings. |
| `resqbox/blackbox.py` | Virtual black box: replays a trace through the detector, cancel window, sends on both links, retries until the ground station confirms. |
| `resqbox/volunteer.py` | Virtual volunteer node (Accept/Decline, stand-by, store and forward) or LoRa gateway (`--role gateway`). |
| `resqbox/lora_air.py` | Simulated LoRa channel: range-limited broadcast, real time-on-air (Semtech formula), random loss. |
| `resqbox/satsim.py` | Simulated two-way satellite link: delay, loss, payload limit, blocked switch, live control. |
| `resqbox/ground_station/` | Server, SQLite store, dispatch logic, escalation timers, dashboard. |
| `resqbox/world/` | Interactive simulation: roads, no-network zones, moving vehicles, crashes, LoRa, satellite passes, ambulances, results export. |
| `firmware/include/resqbox_protocol.h` | The same packet format in C for the ESP32 (HMAC via mbedTLS there, OpenSSL in the test). |
| `firmware/test/` | C test against vectors generated from Python. |
| `scripts/` | Test vectors, detection report, loss experiment, fake-alert sender, trace export. |

## Packet format

All packets share an 11-byte header and end with an 8-byte integrity tag
(HMAC-SHA256 with the device key, truncated). Big-endian.

| Packet | Bytes | Fields after the header |
|---|---|---|
| Header | 11 | type (1) · device ID (4) · message ID (2) · unix time (4) |
| Flash alert | 30 | lat ×1e7 (4) · lon ×1e7 (4) · flags (1: impact, rollover, sudden stop, GPS stale, manual SOS) · seq (1) · retry (1) · tag (8) |
| Full report | 33 | peak g ×100 (2) · speed before ×10 (2) · tilt ° (1) · vehicle type (1) · occupants (1) · hazardous cargo (1) · battery % (1) · speed after (1) · detection ms (2) · seq (1) · retry (1) · tag (8) |
| Acknowledgement | 25 | status (1: received, dispatched, volunteer accepted, stand by) · ETA min (1) · responder ID (4) · tag (8) |

Retries keep the same message ID, so the station merges copies from satellite, gateway
and relay into one alert. A volunteer's Accept is signed with the volunteer's own key;
the crashed box shows it as "help coming" but keeps resending on satellite until the
ground station itself confirms, because only that confirmation is signed with the box's key.

**Confirmation over the relay.** When a copy of the alert reaches the station through a
volunteer (store and forward) or a LoRa gateway, the station returns its signed
confirmation in the HTTP reply. The carrier broadcasts it over LoRa (repeated every 5 s
for a minute). The carrier cannot forge or change it, because it is signed with the
crashed box's own key, so the box stops resending exactly as if it had come by satellite.
In the field this reaches the car when the carrier is back in LoRa range (for example
arriving at the scene) or when any gateway in range has it.

## Tests

```bash
pytest -q                     # 108 tests: protocol, tamper rejection, detection, links, ground station, API
make -C firmware/test         # C encoder vs Python vectors, byte for byte (gcc + OpenSSL headers)
python scripts/detection_report.py
python scripts/loss_experiment.py --runs 1000
python scripts/send_fake_alert.py   # with the demo running: forged packets must be rejected
```

## Results so far (simulation only)

These come from simulated data. They check that the logic does what it should; they say
nothing yet about real-world accuracy. The real results table is filled in Phase 4 from
bench, toy-car and road runs.

**Crash detection, 20 noise seeds per scenario** (`scripts/detection_report.py`, real-car thresholds):

| Scenario | Is a crash? | Flagged | Median decision time | What the box does |
|---|---|---|---|---|
| Frontal crash, 60 km/h, 9 g | yes | 20/20 | 1.0 s | alert after 15 s window |
| Rollover, 50 km/h | yes | 20/20 | 2.0 s | alert after 15 s window |
| Two-wheeler fall, 40 km/h | yes | 20/20 | 2.0 s | alert after 15 s window |
| Pothole, 50 km/h, 5 g spike | no | 0/20 | – | nothing |
| Hard braking, 0.9 g from 60 km/h | no | 0/20 | – | nothing |
| Speed breaker | no | 0/20 | – | nothing |
| Door slam | no | 0/20 | – | nothing |
| Box knocked onto its side while parked | no | 0/20 | – | nothing (was 20/20 false flags in v0.1) |
| Parked car hit side-on, 13 g | yes | 20/20 | 0.0 s | alert after 15 s window (severe-impact rule) |

**Delivery under satellite loss** (`scripts/loss_experiment.py`, 1000 crashes per row,
design-doc timers: resend every 30 s, 10-60 s delay each way, give up after 10 min):

| Loss each way | Reached station | Median to station | Confirmed back at box | Median to confirmation | 95th pct | Avg transmissions |
|---|---|---|---|---|---|---|
| 0% | 100% | 35 s | 100% | 68 s | 97 s | 2.7 |
| 10% | 100% | 38 s | 100% | 73 s | 120 s | 3.0 |
| 30% | 100% | 44 s | 100% | 89 s | 191 s | 3.8 |
| 50% | 100% | 54 s | 100% | 132 s | 369 s | 5.9 |

**Fake alerts** (`scripts/send_fake_alert.py`): wrong key, altered location, unregistered
device and truncated packet were all rejected; no alert was created.

## Known limitations and failures

- **Fixed in v0.2: a box that falls on its side while parked** used to be flagged every
  time (impact + tilt). Rollover now needs recent motion. Trade-off: a parked car that is
  hit and rolled by another vehicle only alerts if the impact is severe (≥12 g), since
  impact alone below that is not enough.
- **Thresholds are design targets, not validated.** 4 g impact, 60° rollover and
  20→3 km/h stop come from the design doc. The sensor traces are synthetic shapes.
  Nothing has been tested on a real vehicle.
- **The satellite link is simulated.** It models delay, loss and size only, not any real
  service, coverage, cost or licensing (satellite devices need DoT permission in India).
- **Fixed in v0.2: with the satellite blocked, the car now gets the station's
  confirmation** through the volunteer or gateway that carried the alert. It still
  needs that carrier to come back within LoRa range; if nobody does, the box keeps
  resending until its battery floor.
- **With the satellite blocked and no volunteer accepting, nothing gets through** unless
  a LoRa gateway is in range. The relay depends on a volunteer pressing Accept.
- **Volunteer nodes cannot check the alert's tag** (they don't hold the box's key);
  the ground station does. A forged LoRa alert could make a volunteer's screen light up.
  A public-key signature would fix this at the cost of a bigger packet.
- **Demo keys are derived from the device ID** (`demo_key()`), for convenience only.
  Real devices need a random per-device key provisioned at the factory.
- Volunteer positions are a fixed list plus heartbeats; vehicles in a dead zone cannot
  report where they are, so ranking uses their last known position.
- ETA is straight-line distance × 1.5 at 35 km/h from mock ambulance bases.

## Timers

| | Demo profile | Real profile (design doc) |
|---|---|---|
| Cancel window | 15 s | 15 s |
| Box resend interval | 5 s | 30 s |
| Alert next volunteer if nobody accepted | 20 s | 2 min |
| Flag to a human dispatcher | 35 s | 3 min |

`python -m resqbox.ground_station --profile real` and `python -m resqbox.blackbox --profile real`.

## Running pieces separately

```bash
python -m resqbox.lora_air --range-km 5 --sf 9
python -m resqbox.satsim --loss 0.3 --delay 10 60
python -m resqbox.ground_station --profile demo --db resqbox.db
python -m resqbox.volunteer --id 56000101 --policy ask --network-after 30
python -m resqbox.blackbox --scenario rollover --interactive        # ENTER cancels during the window
python -m resqbox.blackbox --sos                                     # manual SOS button
```

Ports: dashboard 8000, satellite uplink 9001 / downlink 9002 / control 9003,
ground-station satellite terminal 9100, LoRa channel 9200 / control 9201.

## Credits

OSRM (Open Source Routing Machine, public demo server, for real road geometry), FastAPI and Uvicorn, Starlette, Pydantic, HTTPX, SQLite, Leaflet 1.9.4 (BSD-2, vendored in
`resqbox/ground_station/static/vendor/leaflet`), OpenStreetMap map tiles and data
(© OpenStreetMap contributors, ODbL), OpenSSL (C test only), pytest. LoRa time-on-air
formula from Semtech AN1200.13. Demo location: Kolli Hills ghat road, Tamil Nadu;
ambulance bases in the demo are mock positions, not real 108 bases.
