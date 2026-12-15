"""Shared ports, demo geography and timer profiles. Everything runs on one laptop."""
from __future__ import annotations

import os
from dataclasses import dataclass

HOST = os.environ.get("RESQBOX_HOST", "127.0.0.1")

GS_HTTP_PORT = int(os.environ.get("RESQBOX_GS_PORT", 8000))   # dashboard + REST + WebSocket
GS_SAT_PORT = 9100        # ground station's satellite downlink terminal (UDP, receives from sat sim)
SAT_UPLINK_PORT = 9001    # black boxes transmit to the "satellite" here
SAT_DOWNLINK_PORT = 9002  # ground station transmits to the "satellite" here
SAT_CONTROL_PORT = 9003   # JSON control/stats for the satellite simulator
LORA_AIR_PORT = 9200      # the simulated LoRa radio channel
LORA_CONTROL_PORT = 9201

SAT_MAX_BYTES = 50        # payload limit of a short-burst satellite message (configurable)


@dataclass(frozen=True)
class Timers:
    retry_s: float              # black box resend interval until the ground station confirms
    next_volunteer_s: float     # ground station: alert next ranked volunteer if nobody accepted
    dispatcher_flag_s: float    # ground station: flag to a human dispatcher
    cancel_window_s: float      # black box: buzzer countdown before sending


TIMERS = {
    # timers from the design doc
    "real": Timers(retry_s=30, next_volunteer_s=120, dispatcher_flag_s=180, cancel_window_s=15),
    # shortened so the whole sequence fits in a 2-minute video
    "demo": Timers(retry_s=5, next_volunteer_s=20, dispatcher_flag_s=35, cancel_window_s=15),
}

# --- demo geography: Kolli Hills ghat road (Namakkal district, Tamil Nadu) ---
# A 70-hairpin hill road with patchy mobile coverage. Positions are approximate
# and the ambulance bases are MOCK locations for the demo, not real 108 bases.
CRASH_SITE = (11.2612, 78.3221)

VOLUNTEERS = [
    # id,        name,                          kind,        lat,     lon
    (0x56000101, "TNSTC bus TN-28-N-1101",      "bus",       11.2675, 78.3290),
    (0x56000102, "Milk van TN-28-AK-4410",      "truck",     11.2480, 78.3075),
    (0x56000103, "Tourist cab TN-30-Z-7781",    "car",       11.2895, 78.3460),
    (0x56000104, "Ambulance 108 (Semmedu)",     "ambulance", 11.3010, 78.3560),
]

AMBULANCE_BASES = [
    ("108 base (mock) Semmedu",         11.3010, 78.3560),
    ("108 base (mock) Karavalli foothills", 11.2230, 78.2410),
    ("108 base (mock) Namakkal GH",     11.2190, 78.1670),
]

DEVICES = [
    # registered black boxes: id, label, vehicle
    (0xB0C5A001, "Car TN-28-BX-2024", "car"),
    (0xB0C5A002, "Two-wheeler TN-28-AF-9912", "two_wheeler"),
]
DEFAULT_DEVICE = DEVICES[0][0]
