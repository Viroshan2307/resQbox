"""Default region: Kolli Hills ghat road, Namakkal district, Tamil Nadu.

Waypoints are approximate. When the dashboard is opened with internet access, the
browser asks the public OSRM router for the real road geometry between these
waypoints and sends it to the server (cached in roads_cache.json). Without
internet the built-in approximate paths below are used.

Ambulance bases and hospitals are MOCK positions for the demo, not real 108 bases.
"""
from __future__ import annotations

import math

REGION_NAME = "Kolli Hills ghat road (Namakkal, Tamil Nadu)"
CENTER = (11.265, 78.27)

NAMAKKAL = (11.2189, 78.1674)
KARAVALLI = (11.2390, 78.2450)     # foot of the ghat
SOLAKKADU = (11.2860, 78.3200)     # top of the 70 hairpins, junction
SEMMEDU = (11.2783, 78.3505)
ARIYUR = (11.3320, 78.3880)

# route id -> (name, OSRM waypoints)
ROUTE_WAYPOINTS = {
    "R1": ("Namakkal to Kolli Hills ghat road", [NAMAKKAL, KARAVALLI, SOLAKKADU]),
    "R2": ("Solakkadu to Semmedu and Ariyur", [SOLAKKADU, SEMMEDU, ARIYUR]),
}

# no-network zones as fractions of a route's length: (name, route, from, to)
DEAD_ZONES = [
    ("Ghat section: no mobile signal", "R1", 0.52, 0.93),
    ("Ariyur forest stretch: no mobile signal", "R2", 0.55, 1.0),
]

# name, place, trauma-capable
HOSPITALS = [
    ("Government Hospital Namakkal (mock, trauma care)", NAMAKKAL, True),
    ("Semmedu Primary Health Centre (mock, first aid)", SEMMEDU, False),
]
AMBULANCE_BASES = [
    ("108 base (mock) Namakkal", NAMAKKAL),
    ("108 base (mock) Semmedu", SEMMEDU),
]

# id, name, kind, route, fraction along, direction, speed km/h, is the user's car
VEHICLES = [
    (0xB0C5A001, "Your car TN-28-BX-2024", "car", "R1", 0.30, +1, 40, True),
    (0x56000101, "TNSTC bus TN-28-N-1101", "bus", "R1", 0.78, -1, 30, False),
    (0x56000102, "Milk van TN-28-AK-4410", "truck", "R1", 0.58, +1, 32, False),
    (0x56000103, "Tourist cab TN-30-Z-7781", "car", "R2", 0.15, +1, 35, False),
    (0xB0C5A002, "Two-wheeler TN-28-AF-9912", "two_wheeler", "R1", 0.66, -1, 35, False),
    (0x56000105, "Timber lorry TN-28-C-3301", "truck", "R2", 0.75, -1, 25, False),
    (0x56000106, "Estate jeep TN-28-J-5120", "car", "R1", 0.88, -1, 28, False),
]


def _zigzag(a, b, n_turns=0, amp_km=0.0, steps=40):
    """Approximate path from a to b; with turns it imitates hairpin bends."""
    pts = []
    dlat, dlon = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dlat, dlon) or 1e-9
    nlat, nlon = -dlon / length, dlat / length      # unit normal (degrees)
    amp = amp_km / 111.0
    for i in range(steps + 1):
        f = i / steps
        off = amp * math.sin(f * math.pi * n_turns) if n_turns else 0.0
        pts.append((a[0] + f * dlat + off * nlat, a[1] + f * dlon + off * nlon))
    return pts


def fallback_routes() -> dict[str, list[tuple[float, float]]]:
    r1 = _zigzag(NAMAKKAL, KARAVALLI, steps=20) + _zigzag(KARAVALLI, SOLAKKADU, n_turns=14, amp_km=0.45, steps=160)[1:]
    r2 = _zigzag(SOLAKKADU, SEMMEDU, n_turns=2, amp_km=0.3, steps=20) + _zigzag(SEMMEDU, ARIYUR, n_turns=4, amp_km=0.5, steps=40)[1:]
    return {"R1": r1, "R2": r2}
