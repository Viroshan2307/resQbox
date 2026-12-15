"""Virtual black box: stands in for the ESP32 + IMU + GPS + LoRa + satellite modem.

It replays a simulated sensor trace through the real detection code, runs the
cancel window, then sends the flash alert and full report on LoRa and
satellite at once, and keeps resending until the ground station confirms.

Run (with lora_air, satsim and the ground station already up):
    python -m resqbox.blackbox --scenario frontal_crash
    python -m resqbox.blackbox --scenario pothole            # should NOT alert
    python -m resqbox.blackbox --scenario dropped_on_seat --cancel-after 6
    python -m resqbox.blackbox --sos                          # manual SOS button
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from pathlib import Path

from . import config
from .detection import CancelState, CancelWindow, CrashDetector, DetectorConfig
from .geo import distance_km
from .log import Log
from .lora_air import unwrap, wrap
from .netsim import open_udp
from .protocol import (Ack, AckStatus, CrashFlags, FlashAlert, FullReport, IntegrityError, PacketType,
                       VehicleType, decode, demo_key, flag_names, peek_header)
from .sensors import SCENARIOS

log = Log("BLACK-BOX", "red")

SAT_TX_BATTERY_COST = 0.4   # % per satellite transmission (illustrative, not measured)
BATTERY_FLOOR = 15.0


class VirtualBlackBox:
    def __init__(self, a):
        self.a = a
        self.dev = a.device
        self.key = demo_key(self.dev)
        self.lat, self.lon = a.lat, a.lon
        self.timers = config.TIMERS[a.profile]
        self.battery = 100.0
        self.ground_ack: Ack | None = None
        self.volunteer_acks: dict[int, Ack] = {}
        self.confirmed = asyncio.Event()
        self.summary: dict = {"scenario": a.scenario or "sos", "device": f"{self.dev:08X}"}
        self.msg_id = int(time.time()) & 0xFFFF

    # ------------------------------------------------------------- radios
    async def start_radios(self):
        self.sat = await open_udp(self._on_sat)
        self.lora = await open_udp(self._on_lora)
        self.lora.send(wrap(self.dev, self.lat, self.lon), (config.HOST, config.LORA_AIR_PORT))   # beacon

    def tx_both(self, raw: bytes, label: str):
        self.lora.send(wrap(self.dev, self.lat, self.lon, raw), (config.HOST, config.LORA_AIR_PORT))
        self.sat.send(raw, (config.HOST, config.SAT_UPLINK_PORT))
        self.battery = max(0.0, self.battery - SAT_TX_BATTERY_COST)
        log.info(f"TX {label} ({len(raw)} B) on LoRa + satellite  [battery {self.battery:.1f}%]")

    def _on_sat(self, raw: bytes, _addr):
        self._handle_ack(raw, "satellite")

    def _on_lora(self, frame: bytes, _addr):
        try:
            _, _, _, raw = unwrap(frame)
            if peek_header(raw)[0] is PacketType.ACK:
                self._handle_ack(raw, "LoRa")
        except Exception:
            pass

    def _handle_ack(self, raw: bytes, via: str):
        try:
            ptype, dev, msg, _ = peek_header(raw)
        except Exception:
            return
        if ptype is not PacketType.ACK or msg != self.msg_id:
            return
        if dev == self.dev:
            # From the ground station, signed with OUR key: trust it.
            try:
                ack = decode(raw, self.key)
            except IntegrityError:
                log.bad("ACK with bad tag ignored (possible spoof)")
                return
            if self.ground_ack is None:
                self.ground_ack = ack
                self.summary["ground_ack_t"] = time.time()
                self.summary["eta_min"] = ack.eta_min
                self.summary["confirmed_via"] = "satellite" if via == "satellite" else "LoRa relay"
                how = via if via == "satellite" else "LoRa (station-signed confirmation carried by a volunteer/gateway)"
                log.good(f"GROUND STATION CONFIRMED via {how}: ambulance dispatched, ETA {ack.eta_min} min")
                log.good("LED: steady GREEN   BUZZER: confirmation tone   (resending stopped)")
                self.confirmed.set()
        else:
            # A volunteer's Accept. Signed with the volunteer's key, which the box does not
            # hold, so it is shown as help-coming but does not stop the satellite retries.
            ack = decode(raw, None)
            if ack.status == AckStatus.VOLUNTEER_ACCEPTED and ack.responder_id == self.dev \
                    and dev not in self.volunteer_acks:
                self.volunteer_acks[dev] = ack
                self.summary.setdefault("volunteer_ack_t", time.time())
                log.good(f"VOLUNTEER {dev:08X} ACCEPTED over LoRa: help is coming (LED: AMBER). "
                         f"Still waiting for ground-station confirmation.")

    # ------------------------------------------------------------- sensing
    async def monitor(self) -> tuple | None:
        trace = SCENARIOS[self.a.scenario](seed=self.a.seed)
        cfg = DetectorConfig.bench() if self.a.bench else DetectorConfig()
        det = CrashDetector(cfg)
        log.info(f"monitoring: scenario '{trace.name}' ({trace.description})")
        log.info(f"thresholds: impact {cfg.impact_g} g, rollover {cfg.rollover_deg}°, "
                 f"stop {cfg.stop_from_kmh}->{cfg.stop_to_kmh} km/h in {cfg.stop_within_s}s, {cfg.votes_needed} of 3")
        gps = sorted(trace.gps)
        gi = 0
        t0_wall = time.monotonic()
        realtime_from = max(0.0, trace.event_t - self.a.lead)
        evt = None
        idx = 0
        for idx, s in enumerate(trace.imu):
            while gi < len(gps) and gps[gi][0] <= s.t:
                det.update_gps(*gps[gi])
                gi += 1
            evt = det.update(s)
            if s.t >= realtime_from:
                # pace at real time from a few seconds before the event
                target = (s.t - realtime_from) / self.a.speed
                lag = target - (time.monotonic() - t0_wall)
                if lag > 0.005:
                    await asyncio.sleep(lag)
            else:
                t0_wall = time.monotonic()
            if evt:
                break
        if not evt:
            log.good(f"trace ended: NO CRASH detected (max {det.max_g:.1f} g, tilt {det.tilt_deg:.0f}°). Nothing sent.")
            self.summary["detected"] = False
            return None
        self.summary["detected"] = True
        self.summary["impact_t"] = time.time() - (evt.t - (evt.impact_t or evt.t)) / self.a.speed
        log.bad(f"CRASH DETECTED at t={evt.t:.2f}s: {', '.join(flag_names(evt.flags))}, "
                f"peak {evt.peak_g} g, tilt {evt.tilt_deg}°, {evt.detect_ms} ms after impact")
        return det, evt, trace, idx, gi

    async def cancel_window(self, det, evt, trace, idx, gi) -> tuple[bool, CrashFlags, float]:
        w = CancelWindow(time.monotonic(), self.timers.cancel_window_s)
        cancel_event = threading.Event()
        if self.a.interactive:
            def wait_enter():
                sys.stdin.readline()
                cancel_event.set()
            threading.Thread(target=wait_enter, daemon=True).start()
            log.warn("press ENTER to CANCEL")
        flags, tilt = evt.flags, evt.tilt_deg
        gps = sorted(trace.gps)
        last_beep = -1
        # keep feeding the rest of the trace so rollover/stop seen after the vote are reported
        rest = trace.imu[idx + 1:]
        start_t = rest[0].t if rest else 0
        while True:
            now = time.monotonic()
            el = now - w.started_at
            while rest and rest[0].t - start_t <= el * self.a.speed:
                s = rest.pop(0)
                while gi < len(gps) and gps[gi][0] <= s.t:
                    det.update_gps(*gps[gi])
                    gi += 1
                det.update(s)
                for f, t_evt in ((CrashFlags.ROLLOVER, det.last_rollover_t), (CrashFlags.SUDDEN_STOP, det.last_stop_t)):
                    if t_evt is not None and t_evt >= evt.t - det.cfg.vote_window_s:
                        flags |= f
                tilt = max(tilt, det.tilt_deg)
            if (self.a.cancel_after is not None and el >= self.a.cancel_after) or cancel_event.is_set():
                w.cancel(now)
            st = w.tick(now)
            if st is CancelState.CANCELLED:
                log.good(f"CANCELLED by driver after {el:.1f}s. Event logged locally, nothing sent.")
                self.summary["cancelled"] = True
                return False, flags, tilt
            if st is CancelState.EXPIRED:
                log.bad("cancel window expired, nobody pressed Cancel -> SENDING ALERT")
                return True, flags, tilt
            sec = int(w.remaining(now))
            if sec != last_beep:
                last_beep = sec
                log.warn(f"BEEP  LED flashing RED  cancel window: {w.remaining(now):4.1f}s left")
            await asyncio.sleep(0.05)

    # ------------------------------------------------------------- alerting
    async def alert_loop(self, flags: CrashFlags, evt=None, tilt: float = 0.0):
        now = int(time.time())
        alert = FlashAlert(self.dev, self.msg_id, now, self.lat, self.lon, flags, seq=0, retry=0)
        report = FullReport(self.dev, self.msg_id, now,
                            peak_g=evt.peak_g if evt else 0.0,
                            speed_before_kmh=evt.speed_before_kmh if evt else 0.0,
                            tilt_deg=int(tilt), vehicle_type=VehicleType[self.a.vehicle.upper()],
                            occupants=self.a.occupants, hazardous_cargo=self.a.hazmat,
                            battery_pct=int(self.battery),
                            min_speed_after_kmh=int(evt.min_speed_after_kmh) if evt else 0,
                            detect_ms=evt.detect_ms if evt else 0)
        self.summary.update(alert_sent_t=time.time(), msg_id=self.msg_id, flags=flag_names(flags))
        retry = 0
        while not self.confirmed.is_set():
            alert.retry = report.retry = retry
            alert.seq = report.seq = retry & 0xFF
            self.tx_both(alert.encode(self.key), f"FLASH ALERT msg={self.msg_id} retry={retry}")
            if retry % 2 == 0:
                report.battery_pct = int(self.battery)
                await asyncio.sleep(0.3)
                self.tx_both(report.encode(self.key), f"FULL REPORT msg={self.msg_id}")
            if self.battery <= BATTERY_FLOOR:
                log.bad("battery at floor: stopping retries, LoRa beacon only")
                break
            try:
                await asyncio.wait_for(self.confirmed.wait(), self.timers.retry_s)
            except asyncio.TimeoutError:
                retry += 1
                log.warn(f"no confirmation after {self.timers.retry_s:g}s, resending (retry {retry})")
                if self.a.max_retries is not None and retry > self.a.max_retries:
                    log.bad("max retries reached (test setting), giving up")
                    break
        self.summary["retries"] = retry
        self.summary["confirmed"] = self.confirmed.is_set()

    async def run(self):
        await self.start_radios()
        log.info(f"device {self.dev:08X} at {self.lat:.5f}, {self.lon:.5f}; LED: slow green blink (armed)")
        evt, tilt = None, 0.0
        if self.a.sos:
            log.bad("SOS button held 3 s -> manual alert")
            flags = CrashFlags.MANUAL_SOS
            self.summary["impact_t"] = time.time()
        else:
            got = await self.monitor()
            if not got:
                return self.finish()
            det, evt, trace, idx, gi = got
            send, flags, tilt = await self.cancel_window(det, evt, trace, idx, gi)
            if not send:
                return self.finish()
        await self.alert_loop(flags, evt, tilt)
        await asyncio.sleep(self.a.linger)
        self.finish()

    def finish(self):
        s = self.summary
        if "impact_t" in s:
            for k in ("alert_sent_t", "volunteer_ack_t", "ground_ack_t"):
                if k in s:
                    s[k.replace("_t", "_after_impact_s")] = round(s[k] - s["impact_t"], 1)
        if self.a.summary:
            Path(self.a.summary).write_text(json.dumps(s, indent=2))
        log.info("summary: " + json.dumps({k: v for k, v in s.items() if not k.endswith("_t")}))


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="resQbox virtual black box")
    p.add_argument("--scenario", choices=list(SCENARIOS), default="frontal_crash")
    p.add_argument("--sos", action="store_true", help="manual SOS instead of a sensor scenario")
    p.add_argument("--device", type=lambda s: int(s, 16), default=config.DEFAULT_DEVICE, help="device id, hex")
    p.add_argument("--lat", type=float, default=config.CRASH_SITE[0])
    p.add_argument("--lon", type=float, default=config.CRASH_SITE[1])
    p.add_argument("--profile", choices=list(config.TIMERS), default="demo")
    p.add_argument("--vehicle", choices=[v.name.lower() for v in VehicleType], default="car")
    p.add_argument("--occupants", type=int, default=2)
    p.add_argument("--hazmat", action="store_true", help="vehicle carries hazardous cargo")
    p.add_argument("--cancel-after", type=float, default=None, help="simulate the driver pressing Cancel after N s")
    p.add_argument("--interactive", action="store_true", help="press ENTER to cancel during the window")
    p.add_argument("--bench", action="store_true", help="use bench (toy car) thresholds")
    p.add_argument("--lead", type=float, default=3.0, help="seconds of real-time sensor replay before the event")
    p.add_argument("--speed", type=float, default=1.0, help="replay speed factor")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--max-retries", type=int, default=None)
    p.add_argument("--linger", type=float, default=2.0)
    p.add_argument("--summary", help="write a JSON timing summary here")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)

    async def run():
        await VirtualBlackBox(a).run()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
