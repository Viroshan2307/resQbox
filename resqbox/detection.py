"""Crash detection: impact, rollover and sudden-stop checks, two-of-three vote,
and the 15-second cancel window.

Written to port line-for-line to the ESP32 firmware: no numpy, fixed-size
buffers, one `update()` call per IMU sample (100 Hz) and one `update_gps()`
per GPS fix (1 Hz).

Thresholds are DESIGN TARGETS for a real car, taken from the literature range
(airbag-deploy-level crashes are typically well above 4 g). They have NOT been
validated on a real vehicle; the bench profile is for toy-car tests.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

from .protocol import CrashFlags


@dataclass
class DetectorConfig:
    sample_hz: int = 100
    impact_g: float = 4.0            # |a| at or above this counts as an impact...
    impact_min_samples: int = 2      # ...if it lasts at least this many samples (20 ms)
    severe_impact_g: float = 12.0    # one check alone is enough above this
    rollover_deg: float = 60.0       # gravity tilt past this...
    rollover_hold_s: float = 1.5     # ...held this long...
    motion_floor_kmh: float = 10.0   # ...and only if the vehicle was moving at least this fast
    motion_lookback_s: float = 10.0  # ...in the seconds before the tilt began (no GPS = allowed)
    tilt_lpf_alpha: float = 0.05     # low-pass for the gravity estimate
    stop_from_kmh: float = 20.0      # sudden stop: from above this speed...
    stop_to_kmh: float = 3.0         # ...to below this...
    stop_within_s: float = 4.0       # ...within this many seconds
    vote_window_s: float = 5.0       # checks must agree within this window
    votes_needed: int = 2
    pre_crash_s: float = 5.0         # rolling buffer kept for the full report

    @classmethod
    def bench(cls) -> "DetectorConfig":
        """Toy-car / trolley profile: lower g, lower speeds."""
        return cls(impact_g=1.8, severe_impact_g=6.0, stop_from_kmh=4.0, stop_to_kmh=0.8, motion_floor_kmh=2.0)


@dataclass
class Sample:
    t: float     # seconds
    ax: float    # g, vehicle frame (x forward, y left, z up; 1 g on z at rest)
    ay: float
    az: float


@dataclass
class CrashEvent:
    t: float                     # time the vote passed
    impact_t: float | None       # first impact sample time, if any
    flags: CrashFlags
    peak_g: float
    tilt_deg: float
    speed_before_kmh: float
    min_speed_after_kmh: float
    pre_crash: list[Sample] = field(repr=False, default_factory=list)

    @property
    def detect_ms(self) -> int:
        start = self.impact_t if self.impact_t is not None else self.t
        return max(0, int((self.t - start) * 1000))


class CrashDetector:
    def __init__(self, cfg: DetectorConfig | None = None):
        self.cfg = cfg or DetectorConfig()
        n = int(self.cfg.pre_crash_s * self.cfg.sample_hz)
        self.buffer: deque[Sample] = deque(maxlen=n)
        self.gps: deque[tuple[float, float]] = deque(maxlen=int(max(self.cfg.stop_within_s, self.cfg.motion_lookback_s)) + 10)
        self._grav = [0.0, 0.0, 1.0]
        self._over_count = 0
        self._tilt_since: float | None = None
        self.last_impact_t: float | None = None
        self.last_rollover_t: float | None = None
        self.last_stop_t: float | None = None
        self.peak_g = 0.0
        self._peak_t = -1e9
        self.max_g = 0.0
        self.tilt_deg = 0.0
        self.fired = False

    # --- inputs ---------------------------------------------------------
    def update_gps(self, t: float, speed_kmh: float) -> None:
        self.gps.append((t, speed_kmh))
        c = self.cfg
        if speed_kmh <= c.stop_to_kmh:
            for (t0, v0) in self.gps:
                if v0 >= c.stop_from_kmh and t - t0 <= c.stop_within_s:
                    self.last_stop_t = t
                    break

    def update(self, s: Sample) -> CrashEvent | None:
        c = self.cfg
        self.buffer.append(s)
        mag = math.sqrt(s.ax * s.ax + s.ay * s.ay + s.az * s.az)

        # 1. impact: magnitude over threshold for a minimum duration
        if mag >= c.impact_g:
            self._over_count += 1
            if self._over_count == c.impact_min_samples:
                self.last_impact_t = s.t - (c.impact_min_samples - 1) / c.sample_hz
        else:
            self._over_count = 0
        self.max_g = max(self.max_g, mag)
        if mag > self.peak_g or s.t - self._peak_t > c.vote_window_s:
            self.peak_g, self._peak_t = mag, s.t

        # 2. rollover: low-passed gravity direction vs. vehicle z axis.
        # Skip the update during an impact so the spike does not swing the estimate.
        if mag < 2.0:
            a = c.tilt_lpf_alpha
            self._grav = [g + a * (v - g) for g, v in zip(self._grav, (s.ax, s.ay, s.az))]
        gn = math.sqrt(sum(g * g for g in self._grav)) or 1.0
        self.tilt_deg = math.degrees(math.acos(max(-1.0, min(1.0, self._grav[2] / gn))))
        if self.tilt_deg >= c.rollover_deg:
            if self._tilt_since is None:
                self._tilt_since = s.t
            elif s.t - self._tilt_since >= c.rollover_hold_s and self._was_moving(self._tilt_since):
                self.last_rollover_t = s.t
        else:
            self._tilt_since = None

        if self.fired:
            return None
        return self._vote(s.t)

    def _was_moving(self, t_tilt: float) -> bool:
        """A vehicle at rest does not roll over by itself: a box knocked onto its side
        in a parked car tilts too. Require motion before the tilt began. If there is no
        GPS fix in the window (antenna damaged, tunnel) we cannot tell, so allow it."""
        c = self.cfg
        window = [v for (tg, v) in self.gps if t_tilt - c.motion_lookback_s <= tg <= t_tilt]
        return not window or max(window) >= c.motion_floor_kmh

    # --- decision -------------------------------------------------------
    def _recent(self, t_evt: float | None, now: float) -> bool:
        return t_evt is not None and now - t_evt <= self.cfg.vote_window_s

    def _vote(self, now: float) -> CrashEvent | None:
        c = self.cfg
        flags = CrashFlags.NONE
        if self._recent(self.last_impact_t, now):
            flags |= CrashFlags.IMPACT
        if self._recent(self.last_rollover_t, now):
            flags |= CrashFlags.ROLLOVER
        if self._recent(self.last_stop_t, now):
            flags |= CrashFlags.SUDDEN_STOP
        votes = bin(int(flags) & 0x07).count("1")
        severe = CrashFlags.IMPACT in flags and self.peak_g >= c.severe_impact_g
        if votes >= c.votes_needed or severe:
            self.fired = True
            speeds = [v for (_, v) in self.gps]
            before = [v for (tg, v) in self.gps if self.last_impact_t is None or tg <= self.last_impact_t]
            return CrashEvent(
                t=now,
                impact_t=self.last_impact_t if CrashFlags.IMPACT in flags else None,
                flags=flags,
                peak_g=round(self.peak_g, 2),
                tilt_deg=round(self.tilt_deg, 1),
                speed_before_kmh=max(before or speeds or [0.0]),
                min_speed_after_kmh=min(speeds[-3:] or [0.0]),
                pre_crash=list(self.buffer),
            )
        return None

    def reset(self) -> None:
        self.__init__(self.cfg)


class CancelState(Enum):
    COUNTING = "counting"
    CANCELLED = "cancelled"
    EXPIRED = "expired"   # nobody cancelled: send the alert


class CancelWindow:
    """Buzzer + LED countdown. Driver can cancel; otherwise expires and the alert goes out."""

    def __init__(self, started_at: float, seconds: float = 15.0):
        self.started_at = started_at
        self.seconds = seconds
        self.state = CancelState.COUNTING
        self.cancelled_at: float | None = None

    def remaining(self, now: float) -> float:
        return max(0.0, self.started_at + self.seconds - now)

    def cancel(self, now: float) -> bool:
        if self.state is CancelState.COUNTING and now < self.started_at + self.seconds:
            self.state = CancelState.CANCELLED
            self.cancelled_at = now
            return True
        return False

    def tick(self, now: float) -> CancelState:
        if self.state is CancelState.COUNTING and now >= self.started_at + self.seconds:
            self.state = CancelState.EXPIRED
        return self.state
