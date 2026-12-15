"""One-page results summary of everything that happened in the simulation (Markdown)."""
from __future__ import annotations

import time

from .engine import CRASH_TYPES, World


def _s(x):
    return "–" if x is None else f"{x:.0f} s"


def results_markdown(w: World) -> str:
    a = w.static_snapshot()["assumptions"]
    lines = [
        "# resQbox simulation results",
        "",
        f"Generated {time.strftime('%Y-%m-%d %H:%M')} from the interactive simulation. Region: {w.static_snapshot()['region']}. "
        f"Roads: {w.road_source}. **Satellite link, LoRa channel, sensor data and the 112/108/1033 hand-off are simulated.**",
        "",
        f"Satellite settings at export: loss {w.sat.loss:.0%} each way, "
        f"{'continuous coverage' if w.sat.satellites == 0 else f'{w.sat.satellites} satellite(s), pass every {w.sat.pass_period():.0f} s'}"
        f"{', BLOCKED' if w.sat.blocked else ''}. LoRa range {w.lora_range_km:g} km.",
        "",
        "| # | Vehicle | Crash type | Where | Detected | Outcome | Alert at station | Confirmed at car | Confirmed via | Volunteers | Ambulance ETA | Minutes saved |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    saved = []
    for s in w.sessions.values():
        o = w.outcome(s)
        v = w.vehicles.get(s.vehicle_id)
        where = "mobile signal" if s.in_network else "NO-NETWORK zone"
        st = s.t_station - s.t_crash if s.t_station else None
        cf = s.t_confirmed - s.t_crash if s.t_confirmed else None
        ms = o.get("minutes_saved")
        if ms is not None:
            saved.append(ms)
        lines.append(
            f"| {s.id} | {v.name if v else s.vehicle_id} | {CRASH_TYPES[s.crash_type]} | {where} | "
            f"{'no' if s.state == 'not_detected' else 'yes'} | {s.state} | {_s(st)} | {_s(cf)} | "
            f"{s.confirmed_via or '–'} | {len(s.volunteers)} | {s.eta_min if s.eta_min is not None else '–'} min | "
            f"{'–' if ms is None else f'{ms:.0f} min'} |")
    if not w.sessions:
        lines.append("| – | no crashes simulated yet | | | | | | | | | | |")
    st = w.sat_stats
    lines += [
        "",
        f"Satellite messages: {st['up_sent']} up ({st['up_lost']} lost, {st['waited_for_pass']} waited for a pass), "
        f"{st['down_sent']} down ({st['down_lost']} lost).",
        "",
        "## How \"minutes saved\" is worked out",
        "",
        f"Without resQbox (assumptions, replace with local data): a passer-by finds the crash after "
        f"{a['discovery_min']:g} min, drives to the nearest mobile signal at {a['drive_kmh']:g} km/h (distance taken "
        f"from the map), then needs {a['call_min']:g} min to get through to 108 and explain the location. "
        f"With resQbox: the measured time from the crash to the alert reaching the ground station "
        f"(including the 15 s cancel window). Ambulance at {a['ambulance_kmh']:g} km/h by road, "
        f"{a['scene_min']:g} min on scene.",
    ]
    if saved:
        lines += ["", f"Average minutes saved over {len(saved)} delivered alert(s): **{sum(saved) / len(saved):.1f} min**."]
    return "\n".join(lines) + "\n"
