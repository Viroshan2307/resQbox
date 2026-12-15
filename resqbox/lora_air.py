"""Simulated LoRa radio channel (the "air" between virtual nodes).

Every virtual node (black box, volunteer, gateway) sends UDP frames here with
its own position in a small envelope. The channel delivers each frame to every
OTHER node within range, after the real LoRa time-on-air for that payload, and
drops some frames at random. It is a broadcast medium: there is no addressing.

Envelope (22 bytes, simulation only, never on the real radio):
    b"RQ" | node_id u32 | lat f64 | lon f64 | payload...
An empty payload is a beacon that just registers the node's position.

Run:  python -m resqbox.lora_air --range-km 5 --sf 9
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import struct
import time

from . import config
from .geo import distance_km
from .log import Log
from .netsim import open_udp
from .protocol import peek_header

ENV_FMT = ">2sIdd"
ENV_LEN = struct.calcsize(ENV_FMT)
log = Log("LORA-AIR", "cyan")


def wrap(node_id: int, lat: float, lon: float, payload: bytes = b"") -> bytes:
    return struct.pack(ENV_FMT, b"RQ", node_id, lat, lon) + payload


def unwrap(frame: bytes) -> tuple[int, float, float, bytes]:
    magic, nid, lat, lon = struct.unpack_from(ENV_FMT, frame)
    if magic != b"RQ":
        raise ValueError("not a resQbox LoRa frame")
    return nid, lat, lon, frame[ENV_LEN:]


def time_on_air(nbytes: int, sf: int = 9, bw_hz: int = 125_000, cr: int = 1, preamble: int = 8,
                explicit_header: bool = True, crc: bool = True) -> float:
    """Semtech SX127x time-on-air formula (AN1200.13), seconds."""
    t_sym = (2 ** sf) / bw_hz
    de = 1 if (sf >= 11 and bw_hz == 125_000) else 0
    ih = 0 if explicit_header else 1
    num = 8 * nbytes - 4 * sf + 28 + 16 * int(crc) - 20 * ih
    n_payload = 8 + max(math.ceil(num / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25) * t_sym + n_payload * t_sym


class LoRaAir:
    def __init__(self, range_km=5.0, loss=0.05, sf=9, seed=None):
        self.range_km, self.loss, self.sf = range_km, loss, sf
        self.rng = random.Random(seed)
        self.nodes: dict[tuple, tuple[int, float, float, float]] = {}   # addr -> (id, lat, lon, seen)
        self.delivered = self.dropped = 0

    async def start(self, host=config.HOST):
        self.ep = await open_udp(self._on_frame, (host, config.LORA_AIR_PORT))
        self.ctl = await open_udp(self._on_control, (host, config.LORA_CONTROL_PORT))
        log.info(f"channel up on :{config.LORA_AIR_PORT} range={self.range_km} km SF{self.sf} "
                 f"loss={self.loss:.0%} (30 B alert = {time_on_air(30, self.sf) * 1000:.0f} ms on air)")

    def _on_frame(self, frame: bytes, addr):
        try:
            nid, lat, lon, payload = unwrap(frame)
        except Exception:
            return
        self.nodes[addr] = (nid, lat, lon, time.time())
        if not payload:
            return
        try:
            ptype, dev, msg, _ = peek_header(payload)
            what = f"{ptype.name} dev={dev:08X} msg={msg}"
        except Exception:
            what = f"{len(payload)}B"
        toa = time_on_air(len(payload), self.sf)
        heard_by = []
        for other, (oid, olat, olon, _) in list(self.nodes.items()):
            if other == addr:
                continue
            d = distance_km(lat, lon, olat, olon)
            if d > self.range_km:
                continue
            if self.rng.random() < self.loss:
                self.dropped += 1
                continue
            self.delivered += 1
            heard_by.append(f"{oid:08X}@{d:.1f}km")
            asyncio.get_running_loop().call_later(toa, self.ep.send, frame, other)
        log.info(f"{nid:08X} tx {what} ({toa * 1000:.0f} ms) -> heard by {', '.join(heard_by) or 'nobody in range'}")

    def _on_control(self, data: bytes, addr):
        try:
            cmd = json.loads(data)
        except ValueError:
            return
        for k in ("range_km", "loss"):
            if k in cmd:
                setattr(self, k, float(cmd[k]))
        self.ctl.send(json.dumps({"range_km": self.range_km, "loss": self.loss, "sf": self.sf,
                                  "nodes": len(self.nodes), "delivered": self.delivered,
                                  "dropped": self.dropped}).encode(), addr)


def main(argv=None):
    p = argparse.ArgumentParser(description="resQbox simulated LoRa channel")
    p.add_argument("--range-km", type=float, default=5.0)
    p.add_argument("--loss", type=float, default=0.05)
    p.add_argument("--sf", type=int, default=9, choices=range(7, 13))
    p.add_argument("--seed", type=int)
    a = p.parse_args(argv)

    async def run():
        await LoRaAir(a.range_km, a.loss, a.sf, a.seed).start()
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
