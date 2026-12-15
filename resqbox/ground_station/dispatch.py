"""Volunteer ranking, ETA, severity and the MOCK 112 / 108 / 1033 hand-off.

Nothing here contacts a real control room. Each hand-off is a JSON payload
that a real integration (e.g. a state ERSS/CAD API) would receive, stored and
shown on the dashboard.
"""
from __future__ import annotations

from .. import config
from ..geo import distance_km, bearing_deg, compass

HILL_ROAD_FACTOR = 1.5      # road distance / straight-line distance on a ghat road (assumption)
AMBULANCE_KMH = 35.0        # average ambulance speed on a hill road (assumption)

SERVICES = {
    "112": "Emergency Response Support System (police / all-emergency)",
    "108": "Ambulance",
    "1033": "NHAI highway helpline",
}


def rank_volunteers(volunteers: list[dict], lat: float, lon: float) -> list[dict]:
    out = []
    for v in volunteers:
        d = distance_km(v["lat"], v["lon"], lat, lon)
        b = bearing_deg(v["lat"], v["lon"], lat, lon)
        out.append({**v, "distance_km": round(d, 2), "bearing": round(b), "compass": compass(b)})
    return sorted(out, key=lambda v: v["distance_km"])


def nearest_ambulance(lat: float, lon: float) -> tuple[str, float, int]:
    name, blat, blon = min(config.AMBULANCE_BASES, key=lambda b: distance_km(b[1], b[2], lat, lon))
    road_km = distance_km(blat, blon, lat, lon) * HILL_ROAD_FACTOR
    eta = max(1, round(road_km / AMBULANCE_KMH * 60))
    return name, round(road_km, 1), eta


def severity(report: dict | None, flags: list[str]) -> str:
    """Heuristic triage hint for the dispatcher, NOT a medical assessment."""
    score = 0
    if "rollover" in flags:
        score += 2
    if report:
        if report["peak_g"] >= 8:
            score += 2
        elif report["peak_g"] >= 4:
            score += 1
        if report["speed_before_kmh"] >= 60:
            score += 1
        if report.get("hazardous_cargo"):
            score += 2
        if report.get("occupants", 0) >= 4:
            score += 1
    elif "impact" in flags:
        score += 1
    return "high" if score >= 3 else "medium" if score >= 1 else "unknown"


def handoff_payload(service: str, alert: dict, report: dict | None, eta: int, base: str) -> dict:
    return {
        "service": service,
        "service_name": SERVICES[service],
        "mock": True,
        "alert_id": alert["id"],
        "device_id": f"{alert['device_id']:08X}",
        "location": {"lat": alert["lat"], "lon": alert["lon"],
                     "map": f"https://www.openstreetmap.org/?mlat={alert['lat']}&mlon={alert['lon']}#map=16/{alert['lat']}/{alert['lon']}"},
        "crash_time_unix": alert["crash_time"],
        "detected": alert["flags"],
        "severity_hint": alert.get("severity"),
        "report": report,
        "nearest_ambulance": base if service == "108" else None,
        "eta_min": eta if service == "108" else None,
        "source": "resQbox ground station (no-network crash alert)",
    }
