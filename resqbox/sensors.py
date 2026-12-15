"""Simulated IMU (100 Hz) and GPS (1 Hz) traces for crash and non-crash scenarios.

Shapes are simplified from published crash-pulse descriptions (a frontal crash
is a roughly half-sine deceleration pulse of ~100 ms). Amplitudes are
illustrative, not measured. Replace with recorded traces from the real board
(tests/data/*.csv) once hardware exists: `load_csv` reads the same format.
"""
from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

from .detection import Sample

HZ = 100


@dataclass
class Trace:
    name: str
    is_crash: bool
    description: str
    imu: list[Sample] = field(default_factory=list)
    gps: list[tuple[float, float]] = field(default_factory=list)   # (t, speed_kmh)
    event_t: float = 0.0


def _speed_profile(duration, fn):
    return [(float(t), max(0.0, fn(float(t)))) for t in range(int(duration) + 1)]


def _imu(duration, rng, accel_fn, tilt_fn=lambda t: (0.0, 0.0), noise=0.04):
    """accel_fn(t) -> extra (ax, ay, az) in g; tilt_fn(t) -> (pitch, roll) radians."""
    out = []
    for i in range(int(duration * HZ)):
        t = i / HZ
        pitch, roll = tilt_fn(t)
        # gravity in the (tilted) vehicle frame
        gx = -math.sin(pitch)
        gy = math.sin(roll) * math.cos(pitch)
        gz = math.cos(roll) * math.cos(pitch)
        ex, ey, ez = accel_fn(t)
        out.append(Sample(t,
                          gx + ex + rng.gauss(0, noise),
                          gy + ey + rng.gauss(0, noise),
                          gz + ez + rng.gauss(0, noise)))
    return out


def _half_sine(t, t0, width, peak):
    if t0 <= t <= t0 + width:
        return peak * math.sin(math.pi * (t - t0) / width)
    return 0.0


def parked_car_hit(seed=9, at=6.0, duration=14.0) -> Trace:
    """Parked car struck hard by another vehicle (no driver input, speed 0)."""
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (_half_sine(t, at, 0.1, 13.0), _half_sine(t, at, 0.1, 4.0), 0.0))
    gps = _speed_profile(duration, lambda t: 0.0)
    return Trace("parked_car_hit", True, "parked car hit side-on by a truck: 13 g, never moving", imu, gps, at)


def frontal_crash(seed=1, speed=60.0, peak_g=9.0, at=10.0, duration=20.0) -> Trace:
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (-_half_sine(t, at, 0.12, peak_g), 0.0, 0.3 * _half_sine(t, at, 0.12, peak_g / 3)))
    gps = _speed_profile(duration, lambda t: speed if t <= at else 0.0)
    return Trace("frontal_crash", True, f"{speed:.0f} km/h into an obstacle, {peak_g} g half-sine pulse", imu, gps, at)


def rollover(seed=2, speed=50.0, at=10.0, duration=20.0) -> Trace:
    rng = random.Random(seed)

    def roll(t):
        if t < at:
            return (0.0, 0.0)
        return (0.0, min(math.pi * 0.95, (t - at) * math.pi / 1.2))   # rolls onto roof over ~1.2 s

    imu = _imu(duration, rng, lambda t: (-_half_sine(t, at, 0.15, 3.0), _half_sine(t, at + 0.4, 0.1, 5.0), 0.0), roll)
    gps = _speed_profile(duration, lambda t: speed if t <= at else max(0.0, speed - (t - at) * 30))
    return Trace("rollover", True, f"{speed:.0f} km/h, loses control and rolls onto its roof", imu, gps, at)


def two_wheeler_fall(seed=3, speed=40.0, at=8.0, duration=18.0) -> Trace:
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (-_half_sine(t, at + 0.6, 0.08, 4.5), 0.0, 0.0),
               lambda t: (0.0, 0.0 if t < at else min(math.pi / 2, (t - at) * math.pi / 1.0)))
    gps = _speed_profile(duration, lambda t: speed if t <= at else max(0.0, speed - (t - at) * 20))
    return Trace("two_wheeler_fall", True, f"motorcycle at {speed:.0f} km/h skids and falls on its side", imu, gps, at)


def pothole(seed=4, speed=50.0, at=8.0, duration=16.0) -> Trace:
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (0.0, 0.0, _half_sine(t, at, 0.03, 5.0) - _half_sine(t, at + 0.05, 0.03, 2.0)))
    gps = _speed_profile(duration, lambda t: speed)
    return Trace("pothole", False, f"deep pothole at {speed:.0f} km/h: short 5 g vertical spike, no stop", imu, gps, at)


def hard_brake(seed=5, speed=60.0, at=8.0, duration=16.0) -> Trace:
    rng = random.Random(seed)
    brake_s = speed / 3.6 / (0.9 * 9.81)
    imu = _imu(duration, rng, lambda t: (-0.9 if at <= t <= at + brake_s else 0.0, 0.0, 0.0))
    gps = _speed_profile(duration, lambda t: speed if t <= at else max(0.0, speed - (t - at) * speed / brake_s))
    return Trace("hard_brake", False, f"emergency stop from {speed:.0f} km/h at 0.9 g, no impact", imu, gps, at)


def speed_breaker(seed=6, speed=25.0, at=6.0, duration=12.0) -> Trace:
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (0.0, 0.0, _half_sine(t, at, 0.15, 2.2) - _half_sine(t, at + 0.3, 0.15, 1.5)),
               lambda t: (0.15 * math.sin(math.pi * (t - at) / 0.6) if at <= t <= at + 0.6 else 0.0, 0.0))
    gps = _speed_profile(duration, lambda t: speed)
    return Trace("speed_breaker", False, f"speed breaker taken at {speed:.0f} km/h", imu, gps, at)


def door_slam(seed=7, at=5.0, duration=10.0) -> Trace:
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (0.0, _half_sine(t, at, 0.02, 3.5), 0.0))
    gps = _speed_profile(duration, lambda t: 0.0)
    return Trace("door_slam", False, "parked, door slammed hard: 3.5 g lateral spike, 20 ms", imu, gps, at)


def dropped_on_seat(seed=8, at=5.0, duration=12.0) -> Trace:
    """Box falls on its side while parked: an impact spike and a lasting 90° tilt.
    Was a false flag in v0.1; now ignored because rollover needs recent motion."""
    rng = random.Random(seed)
    imu = _imu(duration, rng, lambda t: (0.0, 0.0, -1.0 if at - 0.3 <= t < at else 0.0) if t < at else (0.0, _half_sine(t, at, 0.03, 4.5), 0.0),
               lambda t: (0.0, 0.0 if t < at else math.pi / 2))
    gps = _speed_profile(duration, lambda t: 0.0)
    return Trace("dropped_on_seat", False, "box knocked off its mount, lands on its side (parked)", imu, gps, at)


SCENARIOS = {
    "frontal_crash": frontal_crash,
    "rollover": rollover,
    "two_wheeler_fall": two_wheeler_fall,
    "pothole": pothole,
    "hard_brake": hard_brake,
    "speed_breaker": speed_breaker,
    "door_slam": door_slam,
    "dropped_on_seat": dropped_on_seat,
    "parked_car_hit": parked_car_hit,
}


def save_csv(trace: Trace, path: Path) -> None:
    """Write a trace as CSV: kind,t,a,b,c  (imu: ax,ay,az in g; gps: speed_kmh)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "t", "a", "b", "c"])
        for s in trace.imu:
            w.writerow(["imu", f"{s.t:.3f}", f"{s.ax:.4f}", f"{s.ay:.4f}", f"{s.az:.4f}"])
        for t, v in trace.gps:
            w.writerow(["gps", f"{t:.3f}", f"{v:.2f}", "", ""])


def load_csv(path: Path, is_crash: bool | None = None) -> Trace:
    imu, gps = [], []
    with open(path) as f:
        for row in csv.DictReader(f):
            if row["kind"] == "imu":
                imu.append(Sample(float(row["t"]), float(row["a"]), float(row["b"]), float(row["c"])))
            else:
                gps.append((float(row["t"]), float(row["a"])))
    return Trace(Path(path).stem, bool(is_crash), f"recorded: {path}", imu, gps)


def replay(trace: Trace, detector):
    """Feed a whole trace through a detector, GPS interleaved by time. Returns the CrashEvent or None."""
    gps = sorted(trace.gps)
    gi = 0
    for s in trace.imu:
        while gi < len(gps) and gps[gi][0] <= s.t:
            detector.update_gps(*gps[gi])
            gi += 1
        evt = detector.update(s)
        if evt:
            return evt
    return None
