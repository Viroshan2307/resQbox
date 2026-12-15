"""Virtual volunteer node (bus, truck, cab or ambulance), or a LoRa gateway.

Volunteer: hears a crash alert over LoRa, shows distance and direction, the
driver presses Accept or Decline. Accept is broadcast back over LoRa (the
crashed box and other volunteers hear it). The node keeps a copy of the alert
and uploads it to the ground station once it reaches network coverage
(store and forward). Other volunteers who hear an Accept are told to stand by.

Gateway: a fixed LoRa receiver with internet; forwards everything it hears.

Run:
    python -m resqbox.volunteer --id 56000101 --policy accept --network-after 25
    python -m resqbox.volunteer --id 56000102 --policy ask
    python -m resqbox.volunteer --role gateway --id 47000001 --lat 11.27 --lon 78.33
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time

import httpx

from . import config
from .geo import bearing_deg, compass, distance_km
from .log import Log
from .lora_air import unwrap, wrap
from .netsim import open_udp
from .protocol import Ack, AckStatus, FlashAlert, FullReport, PacketType, decode, demo_key, peek_header, flag_names

GS_URL = f"http://{config.HOST}:{config.GS_HTTP_PORT}"


class VolunteerNode:
    def __init__(self, a):
        self.a = a
        self.id = a.id
        self.key = demo_key(self.id)
        known = {v[0]: v for v in config.VOLUNTEERS}
        name = known[self.id][1] if self.id in known else f"node {self.id:08X}"
        self.name = a.name or name
        self.lat = a.lat if a.lat is not None else (known[self.id][3] if self.id in known else config.CRASH_SITE[0])
        self.lon = a.lon if a.lon is not None else (known[self.id][4] if self.id in known else config.CRASH_SITE[1])
        self.log = Log(("GATEWAY" if a.role == "gateway" else "VOLUNTEER") + f"-{self.id & 0xFF:02X}",
                       "blue" if a.role == "volunteer" else "white")
        self.seen: set[tuple[int, int]] = set()          # (box, msg) alerts already prompted
        self.handled: dict[tuple[int, int], str] = {}    # -> accepted | declined | standby
        self.carry: dict[tuple[int, int], list[bytes]] = {}   # store-and-forward
        self.online = a.role == "gateway" or a.network_after == 0
        self.uploaded: set[bytes] = set()
        self.carrying_back: set[tuple[int, int]] = set()

    async def start(self):
        self.ep = await open_udp(self._on_frame)
        self.beacon()
        self.log.info(f"{self.name} at {self.lat:.4f}, {self.lon:.4f}; role={self.a.role} "
                      f"policy={self.a.policy}; network: {'yes' if self.online else 'NO (dead zone)'}")
        asyncio.create_task(self._beacon_loop())

    def beacon(self, payload: bytes = b""):
        self.ep.send(wrap(self.id, self.lat, self.lon, payload), (config.HOST, config.LORA_AIR_PORT))

    async def _beacon_loop(self):
        while True:
            await asyncio.sleep(5)
            self.beacon()

    # ------------------------------------------------------------ receive
    def _on_frame(self, frame: bytes, _addr):
        try:
            _, slat, slon, raw = unwrap(frame)
            ptype, dev, msg, _ = peek_header(raw)
        except Exception:
            return
        if self.a.role == "gateway":
            if ptype is PacketType.ACK and decode(raw, None).status != AckStatus.VOLUNTEER_ACCEPTED:
                return   # a station confirmation being broadcast back: nothing to forward
            asyncio.create_task(self._upload([raw], "gateway"))
            return
        key = (dev, msg)
        if ptype is PacketType.ALERT:
            # The node cannot check the tag (it does not hold the box's key);
            # the ground station does. Decode for display only.
            pkt: FlashAlert = decode(raw, None)
            if key in self.carry and raw not in self.carry[key]:
                self.carry[key] = [r for r in self.carry[key] if peek_header(r)[0] != PacketType.ALERT] + [raw]
            if key in self.seen:
                return
            self.seen.add(key)
            asyncio.create_task(self._prompt(pkt, raw))
        elif ptype is PacketType.REPORT:
            rep: FullReport = decode(raw, None)
            if key in self.carry and not any(peek_header(r)[0] == PacketType.REPORT for r in self.carry[key]):
                self.carry[key].append(raw)
            if key in self.seen and not getattr(self, f"_rep_{dev}_{msg}", False):
                setattr(self, f"_rep_{dev}_{msg}", True)
                self.log.info(f"  report: {rep.peak_g:.1f} g, {rep.speed_before_kmh:.0f} km/h before, "
                              f"{rep.occupants} occupant(s), {rep.vehicle_type.name.lower()}"
                              f"{', HAZARDOUS CARGO' if rep.hazardous_cargo else ''}")
        elif ptype is PacketType.ACK:
            ack: Ack = decode(raw, None)
            if ack.status == AckStatus.VOLUNTEER_ACCEPTED and dev != self.id:
                k2 = (ack.responder_id, ack.msg_id)
                if self.handled.get(k2) is None:
                    self.handled[k2] = "standby"
                    self.log.warn(f"another volunteer ({dev:08X}) accepted crash {ack.responder_id:08X}/{msg}: STAND BY")

    async def _prompt(self, a: FlashAlert, raw: bytes):
        d = distance_km(self.lat, self.lon, a.lat, a.lon)
        b = bearing_deg(self.lat, self.lon, a.lat, a.lon)
        self.log.bad(f"SCREEN: CRASH ALERT {d:.1f} km {compass(b)} ({b:.0f}°) | {', '.join(flag_names(a.flags))} "
                     f"| box {a.device_id:08X}  [Accept] [Decline]")
        key = (a.device_id, a.msg_id)
        if self.a.policy == "ask":
            loop = asyncio.get_running_loop()
            self.log.warn("type a + ENTER to Accept, d + ENTER to Decline")
            ans = (await loop.run_in_executor(None, sys.stdin.readline)).strip().lower()
            choice = "accept" if ans.startswith("a") else "decline"
        else:
            await asyncio.sleep(self.a.react)
            choice = self.a.policy
        if self.handled.get(key) == "standby" and choice == "accept":
            self.log.info("pressed Accept, but someone already accepted: shown STAND BY")
            return
        if choice == "decline":
            self.handled[key] = "declined"
            self.log.warn("driver pressed DECLINE")
            return
        self.handled[key] = "accepted"
        ack = Ack(self.id, a.msg_id, int(time.time()), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=a.device_id)
        ack_raw = ack.encode(self.key)
        self.beacon(ack_raw)
        self.carry[key] = [raw, ack_raw] + self.carry.get(key, [])
        self.log.good(f"driver pressed ACCEPT: broadcasting over LoRa, heading {compass(b)} {d:.1f} km. "
                      f"Carrying a copy of the alert" + ("" if self.online else " until we reach network"))
        if self.online:
            await self._upload(self.carry[key], "relay")
        elif self.a.network_after is not None and not getattr(self, "_driving_out", False):
            self._driving_out = True   # drives out of the dead zone; reaches coverage after network_after s
            asyncio.create_task(self._reach_network_later())

    # ------------------------------------------------------------ forward
    async def _reach_network_later(self):
        await asyncio.sleep(self.a.network_after)
        self.online = True
        self.log.good(f"reached network coverage {self.a.network_after:g}s after accepting (joined Wi-Fi)")
        for pkts in self.carry.values():
            await self._upload(pkts, "relay")
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                await c.post(f"{GS_URL}/api/volunteers/{self.id}/heartbeat", json={"lat": self.lat, "lon": self.lon})
        except httpx.HTTPError:
            pass

    def _carry_back(self, ack_raw: bytes):
        """Broadcast the station's signed confirmation over LoRa so the crashed car hears it
        even with its satellite path blocked. In the field this reaches the car when this
        vehicle is back in LoRa range (e.g. arriving at the scene); repeated so it is not missed."""
        _, dev, msg, _ = peek_header(ack_raw)
        if (dev, msg) in self.carrying_back:
            return
        self.carrying_back.add((dev, msg))
        self.log.good(f"got the station's confirmation for {dev:08X}/{msg}: broadcasting it back over LoRa")

        async def repeat():
            for _ in range(12):
                self.beacon(ack_raw)
                await asyncio.sleep(5)
        asyncio.create_task(repeat())

    async def _upload(self, packets: list[bytes], path: str):
        # alert first, then report, then our Accept, so the station knows the crash before the Accept
        pending = sorted((p for p in packets if p not in self.uploaded), key=lambda p: p[0])
        if not pending:
            return
        for attempt in range(5):
            try:
                async with httpx.AsyncClient(timeout=3) as c:
                    for p in pending:
                        r = await c.post(f"{GS_URL}/api/ingest", json={"hex": p.hex(), "path": path, "via": self.name})
                        self.uploaded.add(p)
                        ack_hex = r.json().get("ack_hex")
                        if ack_hex:
                            self._carry_back(bytes.fromhex(ack_hex))
                        if path == "relay":
                            self.log.info(f"uploaded {peek_header(p)[0].name} -> ground station: {r.json()}")
                return
            except httpx.HTTPError as e:
                self.log.warn(f"upload failed ({e.__class__.__name__}), retrying")
                await asyncio.sleep(2 ** attempt)


def main(argv=None):
    p = argparse.ArgumentParser(description="resQbox virtual volunteer node / gateway")
    p.add_argument("--id", type=lambda s: int(s, 16), default=config.VOLUNTEERS[0][0], help="node id, hex")
    p.add_argument("--name")
    p.add_argument("--role", choices=["volunteer", "gateway"], default="volunteer")
    p.add_argument("--lat", type=float)
    p.add_argument("--lon", type=float)
    p.add_argument("--policy", choices=["accept", "decline", "ask"], default="accept")
    p.add_argument("--react", type=float, default=4.0, help="seconds before the driver presses a button")
    p.add_argument("--network-after", type=float, default=None,
                   help="seconds after Accept until this vehicle reaches coverage (0 = online now; omit = never)")
    a = p.parse_args(argv)

    async def run():
        await VolunteerNode(a).start()
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
