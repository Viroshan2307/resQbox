"""Satellite link simulator (two-way short-message service).

    black box ──uplink UDP :9001──▶ [delay, loss, size limit] ──▶ ground station UDP :9100
    ground station ──UDP :9002──▶ [delay, loss] ──▶ black box (address learned from its uplink)

This is SIMULATED. It models what matters for the protocol: a payload size
limit, long and variable latency, random loss, and an on/off switch for a
blocked sky view. It does not model any specific commercial service.

Run:  python -m resqbox.satsim --loss 0.3 --delay 10 60
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
from dataclasses import dataclass, field, asdict

from . import config
from .netsim import open_udp
from .protocol import peek_header
from .log import Log

log = Log("SAT-SIM", "magenta")


@dataclass
class SatChannel:
    """Pure decision model, reused by the loss experiment without any sockets."""
    loss: float = 0.0              # probability a message is lost, per direction
    delay_min: float = 2.0         # seconds
    delay_max: float = 8.0
    max_bytes: int = config.SAT_MAX_BYTES
    blocked: bool = False          # no sky view: everything is lost
    rng: random.Random = field(default_factory=random.Random, repr=False)
    # Constellation model (low-orbit IoT satellites pass overhead now and then).
    # satellites = 0 means continuous coverage. Otherwise a satellite is in view for
    # pass_window_s out of every orbit_gap_s / satellites seconds; a message sent
    # between passes waits in the modem for the next one. Demo-scaled numbers.
    satellites: int = 0
    pass_window_s: float = 40.0
    orbit_gap_s: float = 240.0

    def pass_period(self) -> float:
        return self.orbit_gap_s / self.satellites if self.satellites > 0 else 0.0

    def wait_for_pass(self, now: float) -> float:
        """Seconds until a satellite is in view (0 if one is in view now)."""
        period = self.pass_period()
        if period <= self.pass_window_s:
            return 0.0
        phase = now % period
        return 0.0 if phase < self.pass_window_s else period - phase

    def transmit(self, nbytes: int, now: float | None = None) -> float | None:
        """Return the delivery delay in seconds, or None if the message is lost."""
        if self.blocked or nbytes > self.max_bytes:
            return None
        if self.rng.random() < self.loss:
            return None
        wait = self.wait_for_pass(now) if now is not None else 0.0
        return wait + self.rng.uniform(self.delay_min, self.delay_max)


@dataclass
class Stats:
    up_sent: int = 0
    up_lost: int = 0
    down_sent: int = 0
    down_lost: int = 0
    too_big: int = 0


class SatelliteSimulator:
    def __init__(self, channel: SatChannel, gs_addr=(config.HOST, config.GS_SAT_PORT)):
        self.ch = channel
        self.gs_addr = gs_addr
        self.modems: dict[int, tuple] = {}     # device_id -> last uplink address
        self.stats = Stats()

    async def start(self, host=config.HOST):
        self.up = await open_udp(self._on_uplink, (host, config.SAT_UPLINK_PORT))
        self.down = await open_udp(self._on_downlink, (host, config.SAT_DOWNLINK_PORT))
        self.ctl = await open_udp(self._on_control, (host, config.SAT_CONTROL_PORT))
        log.info(f"up on :{config.SAT_UPLINK_PORT} (uplink) :{config.SAT_DOWNLINK_PORT} (downlink) "
                 f"loss={self.ch.loss:.0%} delay={self.ch.delay_min:g}-{self.ch.delay_max:g}s "
                 f"limit={self.ch.max_bytes}B blocked={self.ch.blocked}")

    def _relay(self, data: bytes, dst: tuple, direction: str):
        try:
            ptype, dev, msg, _ = peek_header(data)
            what = f"{ptype.name} dev={dev:08X} msg={msg}"
        except Exception:
            what = f"{len(data)}B unparsed"
        if len(data) > self.ch.max_bytes:
            self.stats.too_big += 1
        delay = self.ch.transmit(len(data))
        if direction == "up":
            self.stats.up_sent += 1
        else:
            self.stats.down_sent += 1
        if delay is None:
            if direction == "up":
                self.stats.up_lost += 1
            else:
                self.stats.down_lost += 1
            reason = "BLOCKED" if self.ch.blocked else ("TOO BIG" if len(data) > self.ch.max_bytes else "LOST")
            log.warn(f"{direction:>4} {what}: {reason}")
            return
        log.info(f"{direction:>4} {what}: delivering in {delay:.1f}s")
        asyncio.get_running_loop().call_later(delay, lambda: (self.down if direction == "up" else self.up).send(data, dst))

    def _on_uplink(self, data: bytes, addr):
        try:
            _, dev, _, _ = peek_header(data)
            self.modems[dev] = addr
        except Exception:
            pass
        self._relay(data, self.gs_addr, "up")

    def _on_downlink(self, data: bytes, addr):
        try:
            _, dev, _, _ = peek_header(data)
        except Exception:
            return
        dst = self.modems.get(dev)
        if dst is None:
            log.warn(f"down: no modem registered for {dev:08X}, dropped")
            return
        self._relay(data, dst, "down")

    def _on_control(self, data: bytes, addr):
        try:
            cmd = json.loads(data)
        except ValueError:
            return
        for k in ("loss", "delay_min", "delay_max", "max_bytes", "blocked"):
            if k in cmd:
                setattr(self.ch, k, type(getattr(self.ch, k))(cmd[k]))
                log.info(f"control: {k} = {getattr(self.ch, k)}")
        reply = {"loss": self.ch.loss, "delay_min": self.ch.delay_min, "delay_max": self.ch.delay_max,
                 "max_bytes": self.ch.max_bytes, "blocked": self.ch.blocked, "stats": asdict(self.stats),
                 "modems": len(self.modems)}
        self.ctl.send(json.dumps(reply).encode(), addr)


def main(argv=None):
    p = argparse.ArgumentParser(description="resQbox satellite link simulator")
    p.add_argument("--loss", type=float, default=0.0, help="loss probability per message, 0-1")
    p.add_argument("--delay", type=float, nargs=2, default=(2.0, 8.0), metavar=("MIN", "MAX"))
    p.add_argument("--max-bytes", type=int, default=config.SAT_MAX_BYTES)
    p.add_argument("--blocked", action="store_true", help="start with no sky view")
    p.add_argument("--seed", type=int, default=None)
    a = p.parse_args(argv)
    ch = SatChannel(a.loss, a.delay[0], a.delay[1], a.max_bytes, a.blocked, random.Random(a.seed))

    async def run():
        await SatelliteSimulator(ch).start()
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
